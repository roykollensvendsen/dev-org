"""The merge pass runs on its own timer, busy lanes or not (issue #1572)."""

from __future__ import annotations

import itertools
import threading

from dev_org.core.merge_timer import MERGE_EVERY_S, MergeTimer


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
    assert [kind for kind, _ in events] == ["loop.merge"] * 6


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
    assert events == ["loop.merge_failed", "loop.merge_failed"]


def test_start_and_stop_run_a_pass_on_a_real_thread() -> None:
    ran = threading.Event()

    def step() -> str:
        ran.set()
        return "ok"

    timer = MergeTimer(step, lambda _k, _p: None)
    timer.start(poll_s=0.01)
    assert ran.wait(5)
    timer.stop(join_s=5)
