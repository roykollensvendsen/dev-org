"""Each merge pass records how long it took and where the time went (issue #4404)."""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.merge.gate import merge_pass_clock
from dev_org.core.merge.gate.merge_timer import MergeTimer

if TYPE_CHECKING:
    from collections.abc import Callable


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _pass_with_a_slow_rerun(clock: FakeClock) -> Callable[[], str]:
    """A pass that reads 17 open PRs, reruns CI for 75 s inside a 5 s hand-back, then arms for 2 s."""

    def rerun() -> None:
        clock.now += 75.0

    def hand_back() -> None:
        clock.now += 5.0
        merge_pass_clock.timed("ci_rerun", rerun)()

    def arm() -> str:
        merge_pass_clock.note_open_prs(17)
        clock.now += 2.0
        return "merged #1"

    def step() -> str:
        merge_pass_clock.timed("hand_back", hand_back)()
        return merge_pass_clock.timed("arm", arm)()

    return step


def test_a_pass_records_its_length_open_prs_and_names_a_step_over_a_minute() -> None:
    clock = FakeClock()
    events: list[tuple[str, dict[str, object]]] = []
    step = _pass_with_a_slow_rerun(clock)
    timer = MergeTimer(step, lambda kind, payload: events.append((kind, payload)), clock=clock)

    assert timer.run_if_due() is True

    timed = dict(events)["merge.pass_timed"]
    assert isinstance(timed["started_at"], str)
    assert timed["seconds"] == 82.0
    assert timed["open_prs"] == 17
    assert timed["steps"] == {"ci_rerun": 75.0, "hand_back": 5.0, "arm": 2.0}  # nested time counts once
    assert timed["slow_steps"] == [{"kind": "ci_rerun", "seconds": 75.0}]


def test_a_failed_pass_is_still_timed() -> None:
    clock = FakeClock()
    events: list[tuple[str, dict[str, object]]] = []

    def broken() -> str:
        clock.now += 3.0
        message = "github down"
        raise RuntimeError(message)

    MergeTimer(broken, lambda kind, payload: events.append((kind, payload)), clock=clock).run_if_due()

    assert [kind for kind, _ in events] == ["loop.merge_failed", "merge.pass_timed"]
    assert events[1][1]["seconds"] == 3.0
    assert events[1][1]["open_prs"] is None


def test_every_pass_on_the_timers_own_thread_is_timed_from_its_start() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    passes = threading.Semaphore(0)

    def step() -> str:
        merge_pass_clock.note_open_prs(3)
        merge_pass_clock.timed("arm", lambda: None)()
        passes.release()
        return "armed"

    before = datetime.now(UTC)
    timer = MergeTimer(step, lambda kind, payload: events.append((kind, payload)), every_s=0.0)
    timer.start(poll_s=0.01)
    assert passes.acquire(timeout=5)
    assert passes.acquire(timeout=5)
    timer.stop()

    timed = [payload for kind, payload in events if kind == "merge.pass_timed"]
    assert len(timed) >= 2
    started = datetime.fromisoformat(str(timed[0]["started_at"]))
    assert before <= started <= datetime.now(UTC)
    assert timed[0]["open_prs"] == 3
    steps = timed[0]["steps"]
    assert isinstance(steps, dict)
    assert set(steps) == {"arm"}


def _step_taking(clock: FakeClock, seconds: float) -> Callable[[], None]:
    def step() -> None:
        clock.now += seconds

    return step


def test_only_steps_over_a_minute_are_named_and_each_by_its_own_kind() -> None:
    clock = FakeClock()
    events: list[tuple[str, dict[str, object]]] = []

    def step() -> str:
        merge_pass_clock.timed("hand_back", _step_taking(clock, 61.0))()
        merge_pass_clock.timed("ci_rerun", _step_taking(clock, 59.0))()
        merge_pass_clock.timed("conflict_repair", _step_taking(clock, 90.0))()
        return "repaired #3"

    MergeTimer(step, lambda kind, payload: events.append((kind, payload)), clock=clock).run_if_due()

    timed = dict(events)["merge.pass_timed"]
    assert timed["steps"] == {"hand_back": 61.0, "ci_rerun": 59.0, "conflict_repair": 90.0}
    assert timed["slow_steps"] == [
        {"kind": "hand_back", "seconds": 61.0},
        {"kind": "conflict_repair", "seconds": 90.0},
    ]


def test_a_timed_step_outside_a_pass_just_runs() -> None:
    assert merge_pass_clock.timed("arm", lambda: "merged #2")() == "merged #2"
