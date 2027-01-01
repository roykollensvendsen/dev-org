"""The merge pass names the seconds of each part of arming (issue #6716)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

from tests.test_merge_pass_clock import FakeClock

from dev_org.core.merge.gate import merge_pass_clock, stale_review
from dev_org.core.merge.gate.merge_timer import MergeTimer
from dev_org.core.observe.watch.stall import watch as stall_watch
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


class _Door:
    """The merge door, opening a stand-in adapter and a merge service that takes 11 s."""

    def __init__(self, clock: FakeClock) -> None:
        self.run_once = _taking(clock, 11.0, SimpleNamespace(reason="armed #1"))

    def adapter(self, _repo: str) -> object:
        return object()

    def service(self, *_args: object, **_kwargs: object) -> object:
        return SimpleNamespace(run_once=self.run_once, on_event=lambda *_a: None)


def _wire(monkeypatch: pytest.MonkeyPatch, clock: FakeClock) -> None:
    """Each part of arming takes its own known seconds on the fake clock."""
    monkeypatch.setattr(merge_pass, "loop_merge_front", lambda _type: _Door(clock))
    monkeypatch.setattr(merge_pass, "merge_event_sink", lambda: lambda *_a: None)
    monkeypatch.setattr(merge_pass, "MergeStateStore", lambda: None)
    monkeypatch.setattr(merge_pass, "keep_gone_pulls", lambda *_a: None)
    monkeypatch.setattr(merge_pass, "loop_merge_snapshots", _taking(clock, 7.0, _PRS))
    monkeypatch.setattr(stale_review, "ask_again", _taking(clock, 2.0, _PRS))
    monkeypatch.setattr(merge_pass, "ask_after_fix", _taking(clock, 1.0, _PRS))
    monkeypatch.setattr(stall_facts, "with_stall_facts", _taking(clock, 13.0, _PRS))
    monkeypatch.setattr(merge_pass, "stall_lanes", _taking(clock, 4.0, []))
    merged = SimpleNamespace(rows=_taking(clock, 1.0, []))
    monkeypatch.setattr(merge_pass, "MergedIssues", lambda _path: merged)

    def watched(snapshots: object, _adapter: object, run_once: Callable[..., object], *_rest: object) -> str:
        clock.now += 0.5  # the stall watch's rules, checked on the pass's result
        return str(getattr(run_once(snapshots), "reason", ""))

    monkeypatch.setattr(stall_watch, "watched_pass", watched)


def test_merge_pass_timed_names_the_seconds_of_each_part_of_arming(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = FakeClock()
    _wire(monkeypatch, clock)
    gateway_type = cast("Callable[..., MergeGateway]", object)
    merge = merge_pass.loop_merge_pass(
        "owner/repo", gateway_type=gateway_type, delivery_running=lambda _n: False
    )
    events: list[tuple[str, dict[str, object]]] = []

    def arm() -> object:
        clock.now += 0.25  # what arming does outside its parts
        return merge()

    timer = MergeTimer(merge_pass_clock.timed("arm", arm), lambda k, p: events.append((k, p)), clock=clock)
    timer.run_if_due()

    steps = dict(events)["merge.pass_timed"]["steps"]
    assert steps == {
        arm_parts.LISTING: 7.0,
        arm_parts.REVIEW_ASKS: 3.0,
        arm_parts.STALL_READS: 18.0,
        arm_parts.MERGE_RUN: 11.5,
        "arm": 0.25,
    }
    assert set(arm_parts.PARTS) <= set(steps)
