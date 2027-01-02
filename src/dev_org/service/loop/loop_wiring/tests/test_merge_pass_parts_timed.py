"""The merge pass names the seconds of each part of arming (issue #6716)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

from dev_org.core.merge.gate import merge_pass_clock, stale_review
from dev_org.core.merge.gate.merge_timer import MergeTimer
from dev_org.core.merge.steps.merge.tests.test_merge_pass_clock import FakeClock
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.foundation.support import memory_jump
from dev_org.service.loop.loop_wiring import arm_parts, merge_pass, stall_facts

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

    from dev_org.core.merge.steps.merge import MergeGateway

_PRS = [{"number": "1"}, {"number": "2"}]


def _taking[T](clock: FakeClock, seconds: float, answer: T) -> Callable[..., T]:
    """A step that takes ``seconds`` on the fake clock and gives ``answer``."""

    def step(*_args: object, **_kwargs: object) -> T:
        clock.now += seconds
        return answer

    return step


class _GitHub:
    """A stand-in adapter; only main's head is read from it directly."""

    def main_head_sha(self) -> str:
        return "m1"


class _Door:
    """The merge door, opening a stand-in adapter and a merge service that takes 11 s."""

    def __init__(self, clock: FakeClock, adapter: object) -> None:
        self.run_once = _taking(clock, 11.0, SimpleNamespace(reason="armed #1"))
        self._adapter = adapter

    def adapter(self, _repo: str) -> object:
        return self._adapter

    def service(self, *_args: object, **_kwargs: object) -> object:
        return SimpleNamespace(run_once=self.run_once, on_event=lambda *_a: None)


def _wire(
    monkeypatch: pytest.MonkeyPatch,
    clock: FakeClock,
    stall_read: Callable[..., object],
    adapter: object | None = None,
) -> None:
    """Each part of arming takes its own known seconds on the fake clock."""
    prs = _PRS if adapter is None else _UNCHANGED
    monkeypatch.setattr(merge_pass, "loop_merge_front", lambda _type: _Door(clock, adapter or object()))
    monkeypatch.setattr(merge_pass, "merge_event_sink", lambda: lambda *_a: None)
    monkeypatch.setattr(merge_pass, "MergeStateStore", lambda: None)
    monkeypatch.setattr(merge_pass, "keep_gone_pulls", lambda *_a: None)
    monkeypatch.setattr(merge_pass, "loop_merge_snapshots", _taking(clock, 7.0, prs))
    monkeypatch.setattr(stale_review, "ask_again", _taking(clock, 2.0, prs))
    monkeypatch.setattr(merge_pass, "ask_after_fix", lambda snapshots, *_a: _taking(clock, 1.0, snapshots)())
    monkeypatch.setattr(stall_facts, "with_stall_facts", stall_read)
    monkeypatch.setattr(merge_pass, "stall_lanes", _taking(clock, 4.0, []))
    merged = SimpleNamespace(rows=_taking(clock, 1.0, []), newest=None)
    monkeypatch.setattr(merge_pass, "MergedIssues", lambda _path: merged)

    def watched(snapshots: object, _adapter: object, run_once: Callable[..., object], *_rest: object) -> str:
        clock.now += 0.5  # the stall watch's rules, checked on the pass's result
        return str(getattr(run_once(snapshots), "reason", ""))

    monkeypatch.setattr(stall_watch, "watched_pass", watched)


def _timed_pass(clock: FakeClock, merge: Callable[[], str]) -> dict[str, float]:
    """The seconds of each step the merge timer's record names for one pass of ``merge``."""
    events: list[tuple[str, dict[str, object]]] = []

    def arm() -> object:
        clock.now += 0.25  # what arming does outside its parts
        return merge()

    timer = MergeTimer(merge_pass_clock.timed("arm", arm), lambda k, p: events.append((k, p)), clock=clock)
    timer.run_if_due()
    return cast("dict[str, float]", dict(events)["merge.pass_timed"]["steps"])


def _loop_merge_pass() -> Callable[[], str]:
    gateway_type = cast("Callable[..., MergeGateway]", object)
    return merge_pass.loop_merge_pass(
        "owner/repo", gateway_type=gateway_type, delivery_running=lambda _n: False
    )


def test_merge_pass_timed_names_the_seconds_of_each_part_of_arming(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = FakeClock()
    _wire(monkeypatch, clock, _taking(clock, 13.0, _PRS))

    steps = _timed_pass(clock, _loop_merge_pass())

    assert steps == {
        arm_parts.LISTING: 7.0,
        arm_parts.REVIEW_ASKS: 3.0,
        arm_parts.STALL_READS: 18.0,
        arm_parts.MERGE_RUN: 11.5,
        "arm": 0.25,
    }
    assert set(arm_parts.PARTS) <= set(steps)


#: Nine open dependency bumps, none changed between passes.
_UNCHANGED = [
    {"number": str(n), "head_sha": f"h{n}", "updated_at": "2027-01-01T19:00:00Z"} for n in range(1, 10)
]

#: What the stall watch reads on a bump whose checks have all passed.
_SETTLED = {"conflict": False, "unfinished_checks": [], "checks": "SUCCESS"}


def _stall_read_at(clock: FakeClock, read: list[str]) -> Callable[..., list[dict[str, object]]]:
    """The stall watch's read at 20 s a pull request, as measured on 01.01, noting whom it read."""

    def stall_read(snapshots: list[dict[str, object]], _adapter: object) -> list[dict[str, object]]:
        clock.now += 20.0 * len(snapshots)
        read.extend(str(s["number"]) for s in snapshots)
        return [{**s, **_SETTLED} for s in snapshots]

    return stall_read


def test_an_unchanged_pull_request_is_not_read_again_by_the_stall_watch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock, read = FakeClock(), list[str]()
    _wire(monkeypatch, clock, _stall_read_at(clock, read), _GitHub())
    merge = _loop_merge_pass()

    _timed_pass(clock, merge)
    first = list(read)
    _timed_pass(clock, merge)

    assert first == [str(n) for n in range(1, 10)]
    assert read == first  # the second pass read none of them again


def test_the_arm_step_takes_under_a_minute_with_nine_unchanged_pull_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock, read = FakeClock(), list[str]()
    _wire(monkeypatch, clock, _stall_read_at(clock, read), _GitHub())
    merge = _loop_merge_pass()

    first = sum(_timed_pass(clock, merge).values())
    second = sum(_timed_pass(clock, merge).values())

    assert first > 180.0
    assert second < 60.0


def test_a_stall_read_that_allocates_is_named_as_the_stall_watch(monkeypatch: pytest.MonkeyPatch) -> None:
    """Issue #6812: a part of the pass that makes memory jump is named by itself in the trace."""
    monkeypatch.setattr(memory_jump, "JUMP_MB", 50.0)  # a light stand-in for the 500 MB bar
    clock, kept = FakeClock(), []

    def allocating(snapshots: object, _adapter: object) -> object:
        kept.append(b"x" * (120 * 1024 * 1024))
        return snapshots

    _wire(monkeypatch, clock, allocating)
    events: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(merge_pass, "merge_event_sink", lambda: lambda k, p: events.append((k, p)))
    _timed_pass(clock, _loop_merge_pass())
    assert [p["step"] for k, p in events if k == "loop.memory_jump"] == [merge_pass.STALL_WATCH]
