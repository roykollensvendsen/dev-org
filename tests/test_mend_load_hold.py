"""A red-main mend is not held back by machine load (issue #4417).

On 25 December mend issue #4409 waited 22 minutes behind a load of 13.5 on 12
cores, while nothing else could merge until it landed.
"""

from __future__ import annotations

import threading
from dataclasses import replace
from typing import TYPE_CHECKING

from tests.test_board_loop import issue

from dev_org.adapters.machines.runtime.machine_load import machine_guard
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.limits import MachineLoad, parse_limits

if TYPE_CHECKING:
    from dev_org.model.board.board import BoardIssue

_GIB = 1024**3
LIMITS = replace(parse_limits(""), load_per_core=1)  # the limit of 25.12: 12 on 12 cores
BUSY = MachineLoad(free_memory=20 * _GIB, load_1m=13.5, cores=12)
BUSY_AND_SHORT = MachineLoad(free_memory=2 * _GIB, load_1m=13.5, cores=12)
MEND = "Main is red: tests fail"

Events = list[tuple[str, dict[str, object]]]


def _titled(number: str, title: str, prio: str = "prio:1") -> BoardIssue:
    body = f"## Expected files\n- src/m{number}.py\n"
    return replace(issue(number, labels=(prio,), body=body), title=title)


def _run(board: list[BoardIssue], reading: MachineLoad, cycles: int = 1) -> tuple[list[str], Events]:
    """Run the loop on ``board``; a started delivery stays on its lane until a later look is held."""
    started: list[str] = []
    events: Events = []
    release = threading.Event()
    lanes: list[threading.Thread] = []

    def deliver(chosen: BoardIssue) -> None:
        started.append(chosen.title)
        lanes.append(threading.current_thread())
        release.wait(5)

    def on_event(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))
        if kind == "loop.lane_held":
            release.set()

    loop = BoardLoop(fetch=lambda: list(board), deliver=deliver, on_event=on_event)
    loop.machine_full = machine_guard(LIMITS, lambda: reading)
    loop.run(max_cycles=cycles, sleep=lambda _s: None, interval_s=0)
    release.set()
    _join(lanes)
    return started, events


def _join(lanes: list[threading.Thread]) -> None:
    """Wait for every delivery thread, so none outlives its test."""
    for lane in lanes:
        lane.join(5)


def _held_titles(events: Events) -> list[object]:
    return [payload.get("title") for kind, payload in events if kind == "loop.lane_held"]


def test_a_mend_starts_above_the_load_limit_while_an_ordinary_issue_is_held() -> None:
    """AC2: at load 13.5 on 12 cores the mend starts, and an ordinary issue waits."""
    board = [_titled("1", MEND), _titled("2", "Add a button", prio="prio:2")]
    started, events = _run(board, BUSY, cycles=2)
    assert started == [MEND]
    assert _held_titles(events) == ["Add a button"]


def test_an_ordinary_issue_alone_is_held_at_the_same_load() -> None:
    """AC2: without a mend on the board the same load starts nothing."""
    started, events = _run([_titled("2", "Add a button")], BUSY)
    assert not started
    assert _held_titles(events) == ["Add a button"]


def test_a_mend_alone_is_never_held_by_load() -> None:
    """AC1: with no other mend running, load above the limit holds no mend."""
    started, events = _run([_titled("1", MEND)], BUSY)
    assert started == [MEND]
    assert not _held_titles(events)


def test_the_memory_floor_still_holds_a_mend() -> None:
    """AC1: a mend waits while free memory is under the floor."""
    started, events = _run([_titled("1", MEND)], BUSY_AND_SHORT)
    assert not started
    assert _held_titles(events) == [MEND]


def test_a_mend_starts_under_load_while_an_ordinary_delivery_runs() -> None:
    """AC1: only another mend on a lane holds a mend back, never an ordinary delivery."""
    board = [_titled("2", "Add a button")]
    readings = [MachineLoad(free_memory=20 * _GIB, load_1m=1.0, cores=12)]
    started: list[str] = []
    events: Events = []
    release = threading.Event()
    lanes: list[threading.Thread] = []

    def deliver(chosen: BoardIssue) -> None:
        started.append(chosen.title)
        lanes.append(threading.current_thread())
        if chosen.title == MEND:
            release.set()
            return
        board.append(_titled("1", MEND))  # main turns red while the ordinary delivery runs
        readings.append(BUSY)
        release.wait(5)

    loop = BoardLoop(fetch=lambda: list(board), deliver=deliver, on_event=lambda k, p: events.append((k, p)))
    loop.machine_full = machine_guard(LIMITS, lambda: readings[-1])
    loop.run(max_cycles=2, sleep=lambda _s: None, interval_s=0)
    release.set()
    _join(lanes)
    assert started == ["Add a button", MEND]
    assert MEND not in _held_titles(events)


def test_a_second_mend_is_held_by_load_while_another_mend_runs() -> None:
    """AC1: the load guard passes a mend only while no other mend is running."""
    board = [_titled("1", MEND), _titled("3", "Main is red: lint fails", prio="prio:2")]
    started, events = _run(board, BUSY, cycles=2)
    assert started == [MEND]
    assert _held_titles(events) == ["Main is red: lint fails"]
