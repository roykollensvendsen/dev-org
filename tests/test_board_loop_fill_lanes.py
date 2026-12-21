"""The loop fills every free lane in one cycle (t-GH-1070).

On 15 December a loop allowed four deliveries never ran more than two: each
cycle started at most one, and the split proposal made a cycle five minutes
long. These tests pin the fix: one cycle fills all free lanes with issues
whose files do not overlap, and the split proposal runs at most once per
30 minutes.
"""

from __future__ import annotations

import threading

from tests.test_board_loop import issue

from dev_org.core.board_loop import BoardLoop
from dev_org.core.board_loop.lanes import overlapping_issues
from dev_org.core.loop_cycle import SPLIT_PROPOSAL_INTERVAL_S, SplitCadence, fill_free_lanes


def _cycle_on(board, *, max_concurrent: int) -> tuple[int, list[str]]:
    """Run exactly one cycle on ``board`` and return (starts, delivered ids).

    Every delivery is held until the cycle is over, so a lane never frees up
    in the middle of the cycle and the starts count only the free lanes.
    """
    release = threading.Event()
    started: list[str] = []
    lock = threading.Lock()
    events: list[tuple[str, dict[str, object]]] = []

    def deliver(chosen):
        with lock:
            started.append(chosen.external_id)
        release.wait(timeout=5)

    def on_event(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))
        if kind == "loop.picked" and len([k for k, _ in events if k == "loop.picked"]) == 1:
            threading.Timer(0.3, release.set).start()

    loop = BoardLoop(
        fetch=lambda: list(board), deliver=deliver, on_event=on_event, max_concurrent=max_concurrent
    )
    starts = loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    lanes = sorted(str(payload["lane"]) for kind, payload in events if kind == "loop.picked")
    assert lanes == ["a", "b", "c", "d"][:starts]
    return starts, sorted(started)


def test_one_cycle_starts_four_deliveries_on_four_free_lanes():
    """AC1/AC3: four free lanes and four eligible issues give four starts at once."""
    board = [
        issue(str(n), labels=("prio:1",), body=f"## Expected files\n- src/m{n}.py\n") for n in range(1, 5)
    ]
    starts, started = _cycle_on(board, max_concurrent=4)
    assert starts == 4
    assert started == ["1", "2", "3", "4"]


def test_one_cycle_leaves_an_overlapping_issue_for_a_later_cycle():
    """AC1: an issue whose files overlap one just started waits, the rest fill lanes."""
    board = [
        issue("1", labels=("prio:1",), body="## Expected files\n- src/shared.py\n"),
        issue("2", labels=("prio:2",), body="## Expected files\n- src/shared.py\n"),
        issue("3", labels=("prio:2",), body="## Expected files\n- src/other.py\n"),
    ]
    starts, started = _cycle_on(board, max_concurrent=4)
    assert starts == 2
    assert started == ["1", "3"]


def test_one_cycle_never_starts_more_than_the_free_lanes():
    """AC1: the filling stops at the lane limit, even with more issues ready."""
    board = [
        issue(str(n), labels=("prio:1",), body=f"## Expected files\n- src/m{n}.py\n") for n in range(1, 6)
    ]
    starts, _started = _cycle_on(board, max_concurrent=2)
    assert starts == 2


def test_fill_free_lanes_stops_when_no_issue_is_left():
    started: list[str] = []
    picks = iter(["b", None, "c"])
    count = fill_free_lanes(
        "a", free_lanes=4, has_free_lane=lambda: True, start=started.append, next_pick=lambda: next(picks)
    )
    assert count == 2
    assert started == ["a", "b"]


def test_fill_free_lanes_starts_no_more_than_the_lanes_free_at_the_start():
    started: list[str] = []
    count = fill_free_lanes(
        "a", free_lanes=2, has_free_lane=lambda: True, start=started.append, next_pick=lambda: "b"
    )
    assert count == 2
    assert started == ["a", "b"]


def test_the_split_proposal_runs_at_most_once_every_thirty_minutes():
    """AC2: the cycles within 30 minutes of a proposal skip it; the next one runs it."""
    now = [0.0]
    calls: list[float] = []

    def propose() -> str:
        calls.append(now[0])
        return ""

    def sleep(seconds: float) -> None:
        now[0] += seconds

    loop = BoardLoop(fetch=list, deliver=lambda _issue: None, propose_splits=propose, clock=lambda: now[0])
    # Cycles ten minutes apart: at 0, 10, 20, 30 and 40 minutes.
    loop.run(max_cycles=5, sleep=sleep, interval_s=SPLIT_PROPOSAL_INTERVAL_S / 3)
    assert calls == [0.0, SPLIT_PROPOSAL_INTERVAL_S]


def test_the_split_cadence_is_due_first_and_then_after_the_interval():
    now = [100.0]
    cadence = SplitCadence(lambda: now[0], interval_s=10)
    assert cadence.due()
    now[0] = 109.0
    assert not cadence.due()
    now[0] = 110.0
    assert cadence.due()


def test_a_free_lane_is_filled_before_the_slow_upkeep_runs():
    """t-GH-2467: the round picks first; merge, split and escalation follow in the same round."""
    now = [0.0]
    order: list[str] = []
    events: list[tuple[str, dict[str, object]]] = []

    def slow(name: str):
        def step() -> str:
            order.append(name)
            now[0] += 120.0  # each upkeep step takes two minutes
            return ""

        return step

    def deliver(chosen) -> None:
        order.append(f"deliver {chosen.external_id}")

    def on_event(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))
        if kind == "loop.picked":
            order.append("picked")

    board = [issue("1", labels=("prio:1",), body="## Expected files\n- src/m1.py\n")]
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=deliver,
        on_event=on_event,
        merge_pass=slow("merge"),
        propose_splits=slow("split"),
        escalate=slow("escalate"),
        clock=lambda: now[0],
    )
    assert loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0) == 1
    upkeep = [step for step in order if step in {"merge", "split", "escalate"}]
    assert upkeep == ["merge", "split", "escalate"]
    assert order.index("picked") < order.index("merge")
    first = [payload for kind, payload in events if kind == "loop.first_pick"]
    assert first == [{"seconds": 0.0, "started": 1}]


def test_a_round_that_picks_nothing_writes_no_first_pick_but_still_runs_upkeep():
    merged: list[str] = []
    events: list[str] = []
    loop = BoardLoop(
        fetch=list,
        deliver=lambda _issue: None,
        on_event=lambda kind, _payload: events.append(kind),
        merge_pass=lambda: merged.append("merge"),
    )
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    assert merged == ["merge"]
    assert "loop.first_pick" not in events


def test_overlap_search_skips_issues_without_a_number():
    no_number = issue("draft-1", body="- src/held.py\n")
    no_files = issue("12", body="## Why\n\nNeeded.\n")
    overlapping = issue("13", body="- src/held.py\n")
    running = [frozenset(), frozenset({"src/held.py"})]
    assert overlapping_issues([no_number, no_files, overlapping], running) == [13]
