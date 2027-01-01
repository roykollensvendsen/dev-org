"""Issue #5986: a split proposal the loop cuts short still journals how it ended."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.board_loop.bounded_step import SPLIT_BOUND_S
from dev_org.core.board.loop.loop_cycle import SPLIT_PROPOSAL_INTERVAL_S
from dev_org.core.observe.flow.flow.diagnosis import issue_durations, issues_durations
from dev_org.core.observe.flow.flow.tests.attempt_trace import attempt_events
from dev_org.entries.commands.diagnose import read_trace

if TYPE_CHECKING:
    from collections.abc import Callable
    from concurrent.futures import Future
    from pathlib import Path

#: What the loop journals, kind and payload, in the order it journals them.
Events = list[tuple[str, dict[str, Any]]]

#: How long one loop runs before a restart on new code ends it.
_LOOP_LIFETIME_S = 30 * 60

#: How long the split proposal works before it ends, on the loop's clock.
_STEP_TAKES_S = 9 * 60

#: The loop's pause between looks at the board.
_LOOK_GAP_S = 60

_REAL_WAIT_S = 5.0


class _Clock:
    """The loop's clock, moved by the test instead of by waiting."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _loop(
    propose_splits: Callable[[], object], events: Events, clock: Callable[[], float] | None = None
) -> BoardLoop:
    return BoardLoop(
        fetch=list,
        deliver=lambda _issue: None,
        on_event=lambda kind, payload: events.append((kind, payload)),
        propose_splits=propose_splits,
        clock=clock,
    )


def _kinds(events: Events) -> list[str]:
    return [kind for kind, _payload in events]


def _wait_for_kind(events: Events, kind: str) -> dict[str, Any]:
    """The first payload of ``kind``, waiting a little for the step's own thread."""
    pause = threading.Event()
    for _ in range(int(_REAL_WAIT_S / 0.01)):
        found = [payload for name, payload in events if name == kind]
        if found:
            return found[0]
        pause.wait(0.01)
    msg = f"no {kind} was journaled"
    raise AssertionError(msg)


def _run_once(loop: BoardLoop) -> None:
    loop.split_bound_s = 0.05
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)


def test_a_cut_short_split_proposal_journals_its_outcome_when_it_ends() -> None:
    events: Events = []
    release = threading.Event()

    def slow() -> str:
        release.wait(timeout=_REAL_WAIT_S)
        return "#41 flagged"

    try:
        _run_once(_loop(slow, events))
        assert "loop.split_proposal" not in _kinds(events)
    finally:
        release.set()
    payload = _wait_for_kind(events, "loop.split_proposal")
    assert payload["flags"] == "#41 flagged"
    assert payload["late"] is True


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_cut_short_split_proposal_that_raises_journals_its_failure() -> None:
    events: Events = []
    release = threading.Event()

    def broken() -> str:
        release.wait(timeout=_REAL_WAIT_S)
        message = "the board read broke"
        raise RuntimeError(message)

    try:
        _run_once(_loop(broken, events))
    finally:
        release.set()
    payload = _wait_for_kind(events, "loop.split_proposal_failed")
    assert payload["error"] == "the board read broke"
    assert payload["late"] is True


def test_a_split_proposal_still_running_at_the_loop_exit_is_journaled_as_abandoned() -> None:
    events: Events = []
    release = threading.Event()
    try:
        _run_once(_loop(lambda: release.wait(timeout=_REAL_WAIT_S), events))
        kinds = _kinds(events)
    finally:
        release.set()
    assert kinds.index("loop.split_proposal_cut_short") < kinds.index("loop.split_proposal_abandoned")


def test_a_split_proposal_ended_in_time_is_not_abandoned_at_the_exit() -> None:
    events: Events = []
    _run_once(_loop(lambda: "no issue needs a split", events))
    assert "loop.split_proposal" in _kinds(events)
    assert "loop.split_proposal_abandoned" not in _kinds(events)


def test_one_reading_of_the_trace_gives_each_issue_its_own_durations(tmp_path: Path) -> None:
    """The evidence split reads the trace once for every open issue, with the same answer per issue."""
    first = ("a-t-GH-2281-aacdbe894916", "2026-12-21T05:14:50+00:00", "2026-12-21T05:38:01+00:00")
    other = ("a-t-GH-2290-0f1e2d3c4b5a", "2026-12-21T06:00:00+00:00", "2026-12-21T06:40:00+00:00")
    lines = [*attempt_events(2281, *first, pr=True), *attempt_events(2290, *other, pr=True)]
    trace = tmp_path / "follow.jsonl"
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    records = read_trace(trace)
    together = issues_durations(records, [2281, 2290, 7])
    assert together == {number: issue_durations(records, number) for number in (2281, 2290, 7)}
    assert together == {2281: [1391], 2290: [2400], 7: []}


def test_a_split_proposal_ends_a_split_issue_within_one_loop_lifetime() -> None:
    """Under the real bound and cadence, a nine-minute proposal is journaled before a restart."""
    clock = _Clock()
    events: Events = []
    release = threading.Event()

    def bounded_wait(future: Future[object], bound_s: float) -> bool:  # the bound passes on the loop's clock
        clock.now += bound_s
        return future.done()

    def propose() -> str:
        release.wait(timeout=_REAL_WAIT_S)
        return "#5986 kept whole"

    def sleep(seconds: float) -> None:
        clock.now += seconds
        if clock.now >= _STEP_TAKES_S and not release.is_set():
            release.set()
            _wait_for_kind(events, "loop.split_proposal")

    loop = _loop(propose, events, clock=clock)
    loop.split_wait = bounded_wait
    looks = _LOOP_LIFETIME_S // _LOOK_GAP_S
    loop.run(max_cycles=looks, sleep=sleep, interval_s=_LOOK_GAP_S, tick_interval_s=_LOOK_GAP_S)
    assert loop.split_bound_s == SPLIT_BOUND_S
    assert SPLIT_PROPOSAL_INTERVAL_S >= _LOOP_LIFETIME_S  # so one lifetime starts the proposal once
    assert _kinds(events).count("loop.split_proposal_cut_short") == 1
    ended = _wait_for_kind(events, "loop.split_proposal")
    assert ended["flags"] == "#5986 kept whole"
    assert ended["seconds"] < _LOOP_LIFETIME_S
    assert "loop.split_proposal_abandoned" not in _kinds(events)
