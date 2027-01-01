"""The loop's real tmux tick raising never stops the loop (DEL-R47, TMUX-R28, issue #6609).

The board loop's own tests hand it a stand-in tick. These hand it the tick the
loop wiring builds, with tmux itself made to fail, as a broken tmux program
would: the loop writes one record naming ``tmux_tick`` and its error in each
look, and it picks and merges as it would with no fault. The guard sits in the
board loop and catches ordinary faults only, so an interrupt still ends it.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

import pytest
from tests.loop_lanes import LANE_PREFIX

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring import tmux as loop_tmux

if TYPE_CHECKING:
    from collections.abc import Callable

#: The words of the fault the broken tmux gives.
TMUX_FAULT = "tmux exited with status 1"
#: The tick the loop wiring hands the loop in ``dev-org work``; private, as the loop is its only caller.
WIRED_TICK: Callable[[], None] = vars(loop_tmux)["_tmux_tick"]
#: How long a look waits for the last delivery's lane before reading the board anyway.
WAIT_DEADLINE_S = 10.0


def _slice(number: str) -> BoardIssue:
    """One ready slice the loop may pick."""
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
    )
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    return BoardIssue(external_id=number, title=f"Issue {number}", labels=labels, body=body)


def _no_lane_running() -> bool:
    """True when no delivery lane thread of the loop is still alive."""
    lanes = [thread for thread in threading.enumerate() if thread.name.startswith(LANE_PREFIX)]
    return not any(thread.is_alive() for thread in lanes)


def _wait_for_lanes() -> None:
    """Wait until the last delivery's lane has ended, or the deadline has passed."""
    deadline = time.monotonic() + WAIT_DEADLINE_S
    while not _no_lane_running() and time.monotonic() < deadline:
        time.sleep(0.01)


def _broken_tmux(monkeypatch: pytest.MonkeyPatch, error: BaseException) -> None:
    """Make the real tick find tmux and its server, then have tmux fail with ``error``."""

    def claim(*_args: object) -> list[str]:
        raise error

    monkeypatch.setattr(loop_tmux, "_tmux_there", lambda: True)
    monkeypatch.setattr(loop_tmux, "_tmux_server_up", lambda: True)
    monkeypatch.setattr(loop_tmux, "claim_dedicated_session", claim)


class _Run:
    """A loop with the wiring's real tmux tick over a board that gains one issue per look."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []
        self.reads = 0
        self.delivered: list[str] = []
        self.merges = 0
        self.loop = BoardLoop(
            fetch=self._fetch,
            deliver=self._deliver,
            merge_pass=self._merge,
            tmux_tick=WIRED_TICK,
            on_event=lambda kind, payload: self.events.append((kind, payload)),
        )

    def _fetch(self) -> list[BoardIssue]:
        _wait_for_lanes()  # an issue whose lane still runs is not picked again (issues #5818, #5824)
        self.reads += 1
        return [_slice(str(self.reads))]

    def _deliver(self, issue: BoardIssue) -> int:
        self.delivered.append(issue.external_id)
        return 0

    def _merge(self) -> str:
        self.merges += 1
        return "nothing to merge"

    def run(self, looks: int) -> int:
        """Run ``looks`` looks without waiting between them, and let the last lane end."""
        started = self.loop.run(max_cycles=looks, sleep=lambda _s: None, interval_s=0)
        _wait_for_lanes()
        return started

    def failures(self) -> list[dict[str, object]]:
        """The ``loop.cycle_failed`` records the run wrote."""
        return [payload for kind, payload in self.events if kind == "loop.cycle_failed"]


def _work_done(run: _Run, looks: int) -> tuple[int, list[str], int]:
    """How many deliveries the run started, which issues it delivered, and how many merge passes it ran."""
    started = run.run(looks)
    return started, sorted(run.delivered), run.merges


def test_a_tick_that_raises_in_one_look_writes_one_record_and_the_next_look_comes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC1: tmux failing under the real tick in one look is one record naming the tick and its error."""
    _broken_tmux(monkeypatch, RuntimeError(TMUX_FAULT))
    run = _Run()

    run.run(looks=1)
    assert run.failures() == [{"stage": "tmux_tick", "error": TMUX_FAULT}]

    monkeypatch.setattr(loop_tmux, "_tmux_there", lambda: False)  # tmux is gone again; the next look is clean
    run.run(looks=1)

    assert run.failures() == [{"stage": "tmux_tick", "error": TMUX_FAULT}]
    assert run.reads == 2  # the next look came


def test_a_tick_that_raises_in_every_look_leaves_picking_and_merging_as_they_were(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC2: three looks with a failing tick pick and merge exactly as three looks with no tmux at all."""
    monkeypatch.setattr(loop_tmux, "_tmux_there", lambda: False)
    without_fault = _work_done(_Run(), looks=3)

    _broken_tmux(monkeypatch, RuntimeError(TMUX_FAULT))
    run = _Run()
    with_fault = _work_done(run, looks=3)

    assert with_fault == without_fault == (3, ["1", "2", "3"], 3)
    assert [failure["stage"] for failure in run.failures()] == ["tmux_tick"] * 3


def test_an_interrupt_out_of_the_tick_still_ends_the_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC3: the guard catches ordinary faults only, so Ctrl-C inside tmux still stops the loop."""
    _broken_tmux(monkeypatch, KeyboardInterrupt())
    run = _Run()

    with pytest.raises(KeyboardInterrupt):
        run.run(looks=2)

    assert run.failures() == []
    assert run.delivered == []


def test_the_tick_the_wiring_builds_has_no_guard_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC3: the tick lets a fault go up, so the board loop's one guard writes it (no second, silent guard)."""
    _broken_tmux(monkeypatch, RuntimeError(TMUX_FAULT))
    with pytest.raises(RuntimeError, match=TMUX_FAULT):
        WIRED_TICK()
