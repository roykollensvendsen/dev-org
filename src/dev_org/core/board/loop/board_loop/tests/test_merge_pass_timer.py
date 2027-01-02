"""The merge pass runs on its own timer, busy lanes or not (issue #1572)."""

from __future__ import annotations

import argparse
import itertools
import threading
from typing import TYPE_CHECKING, Any

from dev_org.core.board.loop import loop_handover
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.limits import parse_limits
from dev_org.core.merge.drafts import ready_on_ci_round
from dev_org.core.merge.gate.merge_timer import MERGE_EVERY_S, MergeTimer
from dev_org.entries.commands import work
from dev_org.foundation.support import memory_jump
from dev_org.service.hosts import board_wiring
from dev_org.service.loop import loop_events

if TYPE_CHECKING:
    import pytest


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_four_busy_lanes_see_a_pass_every_two_minutes() -> None:
    clock = FakeClock()
    passes: list[float] = []
    events: list[tuple[str, dict[str, object]]] = []
    lanes_free = threading.Event()
    lanes = [threading.Thread(target=lanes_free.wait, daemon=True) for _ in range(4)]
    for lane in lanes:
        lane.start()

    def step() -> str:
        passes.append(clock.now)
        return "no mergeable PR"

    timer = MergeTimer(step, lambda kind, payload: events.append((kind, payload)), clock=clock)

    def wait(seconds: float) -> None:
        assert all(lane.is_alive() for lane in lanes)  # every lane stays busy throughout
        clock.now += seconds
        if clock.now > 10 * 60:
            timer.stop()

    timer.run(wait, poll_s=5.0)
    lanes_free.set()

    assert passes == [0.0, 120.0, 240.0, 360.0, 480.0, 600.0]
    gaps = [b - a for a, b in itertools.pairwise(passes)]
    assert max(gaps) <= MERGE_EVERY_S
    assert [kind for kind, _ in events] == ["loop.merge", "merge.pass_timed"] * 6


def test_a_pass_never_runs_beside_another() -> None:
    clock = FakeClock()
    inside = threading.Event()
    release = threading.Event()
    calls: list[int] = []

    def slow_step() -> str:
        calls.append(1)
        inside.set()
        release.wait(5)
        return "merged #1"

    timer = MergeTimer(slow_step, lambda _k, _p: None, clock=clock)
    first = threading.Thread(target=timer.run_if_due)
    first.start()
    assert inside.wait(5)
    clock.now += 10 * MERGE_EVERY_S  # long overdue, yet the first pass still runs
    assert timer.run_if_due() is False
    release.set()
    first.join(5)
    assert calls == [1]
    assert timer.run_if_due() is True


def test_a_failing_pass_is_journaled_and_the_timer_goes_on() -> None:
    clock = FakeClock()
    events: list[str] = []

    def broken() -> str:
        message = "github down"
        raise RuntimeError(message)

    timer = MergeTimer(broken, lambda kind, _p: events.append(kind), clock=clock)
    assert timer.run_if_due() is True
    clock.now += MERGE_EVERY_S
    assert timer.run_if_due() is True
    assert events == ["loop.merge_failed", "merge.pass_timed"] * 2


def test_start_and_stop_run_a_pass_on_a_real_thread() -> None:
    ran = threading.Event()

    def step() -> str:
        ran.set()
        return "ok"

    timer = MergeTimer(step, lambda _k, _p: None)
    timer.start(poll_s=0.01)
    assert ran.wait(5)
    timer.stop(join_s=5)


def test_dev_org_work_loop_merges_on_the_timer_while_the_loop_is_busy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real command starts the timer; a pass runs while the loop itself never returns to a cycle."""
    events: list[tuple[str, dict[str, object]]] = []
    built: list[dict[str, Any]] = []
    merged = threading.Event()

    def merge_step(*_args: object, **_kwargs: object) -> object:
        def _step() -> str:
            merged.set()
            return "merged #1567"

        return _step

    def loop_from_the_command(**kwargs: Any) -> BoardLoop:
        built.append(kwargs)
        return BoardLoop(fetch=kwargs["fetch"], deliver=lambda _i: None, on_event=kwargs["on_event"])

    def busy_lanes(_args: argparse.Namespace, _loop: BoardLoop) -> int:
        assert merged.wait(5)  # the loop is stuck in its lanes; only the timer can merge
        return 0

    monkeypatch.setattr(board_wiring, "ensure_loop_labels", lambda _repo: None)
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda _repo: [])
    monkeypatch.setattr(
        loop_events, "loop_event_sink", lambda: lambda kind, payload: events.append((kind, payload))
    )
    monkeypatch.setattr(work, "BoardLoop", loop_from_the_command)
    monkeypatch.setattr(ready_on_ci_round, "with_ready_on_ci", merge_step)
    monkeypatch.setattr(work, "_ready_limits", lambda: parse_limits(""))
    monkeypatch.setattr(work, "_run_loop", busy_lanes)
    monkeypatch.setattr(loop_handover, "claim", lambda: None)

    args = argparse.Namespace(
        dry_run=False, repo="owner/repo", loop=True, interval=0, max_concurrent=None, max_cycles=1
    )
    assert work.work(args) == 0
    assert built[0]["merge_pass"] is None  # the cycle no longer runs its own pass
    assert ("loop.merge", {"pass": "merged #1567"}) in events


def test_a_merge_pass_that_allocates_is_named_in_its_timed_record(monkeypatch: pytest.MonkeyPatch) -> None:
    """Issue #6812: the pass's timed record holds memory before and after; a jump names the merge pass."""
    monkeypatch.setattr(memory_jump, "JUMP_MB", 50.0)  # a light stand-in for the 500 MB bar
    events: list[tuple[str, dict[str, object]]] = []
    kept: list[bytes] = []

    def allocating() -> str:
        kept.append(b"x" * (120 * 1024 * 1024))
        return "armed 0"

    MergeTimer(
        allocating, lambda kind, payload: events.append((kind, payload)), clock=FakeClock()
    ).run_if_due()
    assert [kind for kind, _ in events] == ["loop.merge", "loop.memory_jump", "merge.pass_timed"]
    timed = events[-1][1]
    assert isinstance(timed["rss_mb_before"], float)
    assert isinstance(timed["rss_mb_after"], float)
    assert events[1][1]["step"] == "merge_pass"
