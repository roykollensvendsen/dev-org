"""Issue #3174: a slow split proposal neither keeps a free lane empty nor runs unbounded."""

from __future__ import annotations

import threading

from tests.test_board_loop import issue

from dev_org.core.board_loop import BoardLoop
from dev_org.core.board_loop.bounded_step import CUT_SHORT, STILL_RUNNING, BoundedStep

_POLL_S = 0.02


def _board() -> list:
    return [
        issue("1", labels=("prio:1",), body="## Expected files\n- src/m1.py\n"),
        issue("2", labels=("prio:2",), body="## Expected files\n- src/m2.py\n"),
    ]


def _loop(propose_splits, events: list, deliver, clock=None) -> BoardLoop:
    loop = BoardLoop(
        fetch=_board,
        deliver=deliver,
        on_event=lambda kind, payload: events.append((kind, payload)),
        propose_splits=propose_splits,
        max_concurrent=1,
        clock=clock,
    )
    loop.upkeep_poll_s = _POLL_S
    return loop


def test_a_ready_issue_is_picked_while_a_blocking_split_proposal_runs():
    events: list = []
    delivered: list[str] = []
    second_started = threading.Event()

    def propose_splits() -> str:  # blocks far past many look intervals, until the second pick
        second_started.wait(timeout=5.0)
        return "no issue needs a split"

    def deliver(chosen) -> None:
        delivered.append(chosen.external_id)
        if len(delivered) > 1:
            second_started.set()

    loop = _loop(propose_splits, events, deliver)
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    assert second_started.is_set()
    assert sorted(delivered) == ["1", "2"]


def test_a_split_proposal_past_its_bound_is_cut_short_and_traced():
    events: list = []
    release = threading.Event()
    loop = _loop(lambda: release.wait(timeout=5.0), events, lambda _chosen: None)
    loop.split_bound_s = 0.05
    try:
        loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    finally:
        release.set()
    kinds = [kind for kind, _payload in events]
    assert "loop.split_proposal_cut_short" in kinds
    assert "loop.split_proposal" not in kinds


def test_a_cut_short_split_proposal_still_running_is_not_started_twice():
    release = threading.Event()
    calls: list[int] = []

    def slow() -> None:
        calls.append(1)
        release.wait(timeout=5.0)

    step = BoundedStep()
    try:
        first = step.run(slow, 0.02)
        second = step.run(slow, 0.02)
    finally:
        release.set()
    assert (first[0], second[0]) == (CUT_SHORT, STILL_RUNNING)
    assert len(calls) == 1


def test_a_split_proposal_within_its_bound_reports_its_flags():
    events: list = []
    loop = _loop(lambda: "no issue needs a split", events, lambda _chosen: None)
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    flags = [p["flags"] for kind, p in events if kind == "loop.split_proposal"]
    assert flags == ["no issue needs a split"]
