"""Issue #3142: the loop keeps looking at the board, and hears a stop, while upkeep runs."""

from __future__ import annotations

import itertools
import threading
import time

from tests.test_board_loop import issue

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.foundation.support import memory_jump

_POLL_S = 0.02


def _board() -> list:
    return [
        issue("1", labels=("prio:1",), body="## Expected files\n- src/m1.py\n"),
        issue("2", labels=("prio:2",), body="## Expected files\n- src/m2.py\n"),
    ]


def _loop(merge_pass, events: list, delivered: list) -> BoardLoop:
    loop = BoardLoop(
        fetch=_board,
        deliver=lambda chosen: delivered.append(chosen.external_id),
        on_event=lambda kind, payload: events.append((kind, payload)),
        merge_pass=merge_pass,
        max_concurrent=1,
    )
    loop.upkeep_poll_s = _POLL_S
    return loop


def test_each_upkeep_step_writes_its_start_and_its_length():
    events: list = []
    loop = _loop(lambda: None, events, [])
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    started = [p["step"] for kind, p in events if kind == "loop.upkeep_step_started"]
    ended = [p for kind, p in events if kind == "loop.upkeep_step_ended"]
    assert "merge_pass" in started
    assert [p["step"] for p in ended] == started
    assert all(isinstance(p["seconds"], float) for p in ended)


def test_a_lane_freed_while_a_blocking_upkeep_runs_is_filled():
    events: list = []
    delivered: list[str] = []
    second_started = threading.Event()

    def merge_pass() -> None:  # blocks far past many look intervals, until the second pick
        second_started.wait(timeout=5.0)

    def deliver(chosen) -> None:
        delivered.append(chosen.external_id)
        if len(delivered) > 1:
            second_started.set()

    loop = _loop(merge_pass, events, delivered)
    loop.deliver = deliver
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    assert second_started.is_set()
    assert sorted(delivered) == ["1", "2"]


def test_a_stop_asked_while_upkeep_runs_is_honoured_within_two_look_intervals():
    events: list = []
    release = threading.Event()
    in_upkeep = threading.Event()

    def merge_pass() -> None:
        in_upkeep.set()
        release.wait(timeout=5.0)

    loop = _loop(merge_pass, events, [])
    runner = threading.Thread(target=lambda: loop.run(sleep=lambda _s: None, interval_s=0))
    runner.start()
    try:
        assert in_upkeep.wait(timeout=2.0)
        asked = time.monotonic()
        loop.request_stop()
        runner.join(timeout=2.0)
        took = time.monotonic() - asked
    finally:
        release.set()
        runner.join(timeout=5.0)
    assert took < 2 * _POLL_S + 0.5
    assert "loop.stopping" in [kind for kind, _ in events]


class _FakeClock:
    """A clock that moves only when a slow upkeep step says it took two minutes."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def slow_step(self) -> bool:
        self.now += 120.0
        return False


def _merges_during_slow_upkeep(rounds: int) -> tuple[list[float], list]:
    clock = _FakeClock()
    events: list = []
    merged_at: list[float] = []
    loop = BoardLoop(
        fetch=list,
        deliver=lambda _chosen: None,
        on_event=lambda kind, payload: events.append((kind, payload)),
        merge_pass=lambda: merged_at.append(clock.now),
        blockage_check=clock.slow_step,
        propose_splits=clock.slow_step,
        escalate=clock.slow_step,
        clock=clock,
        max_concurrent=1,
    )
    loop.upkeep_poll_s = _POLL_S
    loop.run(max_cycles=rounds, sleep=lambda _s: None, interval_s=0)
    return merged_at, events


def test_no_gap_between_merge_passes_passes_five_minutes_while_upkeep_steps_are_slow():
    merged_at, _events = _merges_during_slow_upkeep(rounds=3)
    gaps = [later - earlier for earlier, later in itertools.pairwise(merged_at)]
    assert len(merged_at) > 3  # the rounds' own passes and at least one between steps
    assert max(gaps) <= 300.0


def test_a_pass_between_upkeep_steps_is_journalled_as_a_merge():
    merged_at, events = _merges_during_slow_upkeep(rounds=1)
    merges = [kind for kind, _ in events if kind == "loop.merge"]
    assert len(merged_at) == 2  # the round's own pass, and one after the slow escalation
    assert len(merges) == len(merged_at)


def test_an_upkeep_step_that_allocates_is_named_with_its_memory(monkeypatch):
    """Issue #6812: each end event holds memory before and after; a jump names the step."""
    monkeypatch.setattr(memory_jump, "JUMP_MB", 50.0)  # a light stand-in for the 500 MB bar
    events: list = []
    kept: list[bytes] = []
    loop = _loop(lambda: kept.append(b"x" * (120 * 1024 * 1024)), events, [])
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    ended = [p for kind, p in events if kind == "loop.upkeep_step_ended"]
    assert all(isinstance(p["rss_mb_before"], float) and isinstance(p["rss_mb_after"], float) for p in ended)
    jumps = [p for kind, p in events if kind == "loop.memory_jump"]
    assert [p["step"] for p in jumps] == ["merge_pass"]
    assert jumps[0]["rise_mb"] > 50.0


def test_a_board_look_that_allocates_is_named(monkeypatch):
    """Issue #6812: a board read that makes memory jump writes loop.memory_jump for the look."""
    monkeypatch.setattr(memory_jump, "JUMP_MB", 50.0)  # a light stand-in for the 500 MB bar
    events: list = []
    kept: list[bytes] = []
    loop = _loop(None, events, [])

    def fetch() -> list:
        kept.append(b"x" * (120 * 1024 * 1024))
        return _board()

    loop.fetch = fetch
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    assert "board_look" in [p["step"] for kind, p in events if kind == "loop.memory_jump"]
