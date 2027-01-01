"""A fault in a look's merge pass, stall watch or tmux tick leaves the loop running (DEL-R47, issue #6466).

Issue #826 guarded the board read, and issues #5551 and #6056 guarded the
merge pass, the stall watch and the tmux tick for their first fault in a
look. These tests cover the cases left: the extra merge pass the upkeep runs
between its slow steps (issue #3977), the stall watch's later read of the
running lanes, and a tmux tick that fails in every look. Each fault is one
``loop.cycle_failed`` naming its own stage, and the next look still comes.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

from tests import test_look_fault_keeps_loop as look_fault

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.merge.gate import stale_review
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring import merge_pass, stall_facts

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    import pytest

#: The words every fault in these tests carries.
BOOM = "boom"
#: How far the test clock moves on each read: past the gap that calls an extra merge pass.
CLOCK_STEP_S = 200.0


def _waiting_issue(number: str) -> BoardIssue:
    """A ready issue that waits to be split, so a look reads the board and starts nothing."""
    body = "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n## Depends on\n\n- nothing\n"
    labels = frozenset({"ready", "type:delivery", "prio:2", "needs:split"})
    return BoardIssue(external_id=number, title=f"issue {number}", labels=labels, body=body)


class _Run:
    """A loop whose every look reads the board once; its events and its reads."""

    def __init__(self, **steps: object) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []
        self.reads = 0
        self.loop = BoardLoop(
            fetch=self._fetch,
            deliver=lambda _issue: 0,
            on_event=lambda kind, payload: self.events.append((kind, payload)),
            **steps,  # type: ignore[arg-type]
        )

    def _fetch(self) -> list[BoardIssue]:
        self.reads += 1
        return [_waiting_issue(str(6400 + self.reads))]

    def run(self, looks: int) -> int:
        """Run ``looks`` looks without waiting between them."""
        return self.loop.run(max_cycles=looks, sleep=lambda _s: None, interval_s=0)

    def failed_stages(self) -> list[object]:
        """The stage each ``loop.cycle_failed`` record of the run names."""
        return [payload["stage"] for kind, payload in self.events if kind == "loop.cycle_failed"]

    def merges(self) -> int:
        """How many merge passes the upkeep started."""
        return sum(
            1
            for kind, payload in self.events
            if kind == "loop.upkeep_step_started" and payload["step"] == "merge_pass"
        )


def _raises_on_call(number: int) -> Callable[[], str]:
    """A merge pass that raises ``boom`` on its ``number``-th call and answers quietly on the rest."""
    calls: list[int] = []

    def step() -> str:
        calls.append(1)
        if len(calls) == number:
            raise RuntimeError(BOOM)
        return "nothing to merge"

    return step


def _jumping_clock() -> Callable[[], float]:
    """A clock that moves ``CLOCK_STEP_S`` seconds on every read."""
    now = [0.0]

    def clock() -> float:
        now[0] += CLOCK_STEP_S
        return now[0]

    return clock


def test_a_raising_extra_merge_pass_between_upkeep_steps_writes_one_fault_named_merge() -> None:
    """AC1: the merge pass raising when the upkeep runs it a second time is one ``merge`` fault, and the next look comes."""
    run = _Run(merge_pass=_raises_on_call(2), escalate=lambda: "calm", clock=_jumping_clock())

    run.run(looks=2)

    assert run.merges() >= 3  # the first look's own pass, its extra pass, and the next look's pass
    assert run.failed_stages() == ["merge"]
    assert run.reads >= 2


def _lanes_raising(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[[], str]:
    """The loop's real merge pass, whose read of the running lanes raises ``boom``."""

    def raising(*_args: object) -> object:
        raise RuntimeError(BOOM)

    built = look_fault.stall_watch_raising(monkeypatch, tmp_path)  # wires the pass to test doubles
    monkeypatch.setattr(stall_facts, "with_stall_facts", lambda snapshots, _adapter: snapshots)
    monkeypatch.setattr(stale_review, "ask_again", lambda snapshots, *_args: snapshots)
    monkeypatch.setattr(merge_pass, "mark_awaited", lambda snapshots, _asked: snapshots)
    monkeypatch.setattr(merge_pass, "reviews_asked", lambda _service: set())
    monkeypatch.setattr(merge_pass, "ask_after_fix", lambda snapshots, *_args: snapshots)
    monkeypatch.setattr(merge_pass, "stall_lanes", raising)
    return built


def test_a_raising_read_of_the_running_lanes_writes_one_fault_named_stall_watch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AC2: the stall watch raising after the pull requests were read is named ``stall_watch``, and the loop goes on."""
    run = _Run(merge_pass=_lanes_raising(monkeypatch, tmp_path))

    run.run(looks=2)

    assert run.failed_stages() == ["stall_watch"]
    assert run.reads == 2


def test_a_tmux_tick_that_fails_in_every_look_writes_one_fault_per_look_and_the_loop_runs_on() -> None:
    """AC2: a lasting tmux fault is one ``tmux_tick`` record per look; the ticks between looks only journal it."""

    def tick() -> None:
        raise RuntimeError(BOOM)

    run = _Run(tmux_tick=tick)

    run.loop.run(max_cycles=3, sleep=lambda _s: None, interval_s=2, tick_interval_s=1)

    assert run.failed_stages() == ["tmux_tick"] * 3
    assert run.reads == 3
    assert any(kind == "loop.tmux_tick_failed" for kind, _payload in run.events)


def test_the_quiet_watch_and_the_merge_pass_failing_in_one_look_each_name_their_stage() -> None:
    """AC3: two faults in one look are two records, and the look still read the board."""
    run = _Run(merge_pass=_raises_on_call(1))

    def look(_issues: object, _emit: object) -> None:
        raise RuntimeError(BOOM)

    run.loop.quiet_watch = SimpleNamespace(look=look)  # type: ignore[assignment]

    run.run(looks=2)

    assert run.failed_stages() == ["quiet_watch", "merge", "quiet_watch"]
    assert run.reads == 2
