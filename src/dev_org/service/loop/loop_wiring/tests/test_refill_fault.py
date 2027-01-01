"""The loop's refill step raising never stops the loop or costs a pick (DEL-R47, issue #6722).

The refill runs inside the loop's pick, on every look. These hand the loop the
refill the loop wiring builds, with a fault the step does not catch itself: the
loop writes one record naming ``refill`` and its error in each look, and it
picks and merges as it would with no fault. The guard sits in the board loop
and catches ordinary faults only, so an interrupt still ends the loop.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

import pytest
from tests.loop_lanes import LANE_PREFIX

from dev_org.adapters.agents.groom import refill as groom_refill
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.board.board import BoardIssue, pick
from dev_org.service.loop.loop_wiring.refill_step import idle_refill_step

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.model.backlog.refill_hotspots import Hotspot

#: The words of the fault the refill step lets out.
REFILL_FAULT = "the board gave an issue with no labels"
#: How long a look waits for the last delivery's lane before reading the board anyway.
WAIT_DEADLINE_S = 10.0
#: How the refill step counts the free stock when nothing is broken.
FREE_READY = vars(groom_refill)["free_ready"]


def _slice(number: str) -> BoardIssue:
    """One ready slice the loop may pick."""
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
    )
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    return BoardIssue(external_id=number, title=f"Issue {number}", labels=labels, body=body)


def _wait_for_lanes() -> None:
    """Wait until the last delivery's lane has ended, or the deadline has passed."""
    deadline = time.monotonic() + WAIT_DEADLINE_S
    while time.monotonic() < deadline:
        lanes = [thread for thread in threading.enumerate() if thread.name.startswith(LANE_PREFIX)]
        if not any(thread.is_alive() for thread in lanes):
            return
        time.sleep(0.01)


def _broken_refill(monkeypatch: pytest.MonkeyPatch, error: BaseException) -> None:
    """Make the refill step fail with ``error`` where it counts the free stock, outside its own catch."""

    def count(*_args: object) -> list[BoardIssue]:
        raise error

    monkeypatch.setattr(groom_refill, "free_ready", count)


def _no_board() -> object:
    """The GitHub board; a refill that fails before drafting never opens it."""
    opened = "the refill opened the board"
    raise AssertionError(opened)


def _refilling(
    refill: Callable[[list[BoardIssue], list[str]], object],
) -> Callable[..., BoardIssue | None]:
    """The loop's pick with the refill run on every look, as ``dev-org work`` wires it but in the look's thread."""

    def select(issues: list[BoardIssue], **kwargs: object) -> BoardIssue | None:
        chosen = pick(issues, **kwargs)  # type: ignore[arg-type]
        refill(issues, [])
        return chosen

    return select


class _Run:
    """A loop with the wiring's real refill step over a board that gains one issue per look."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []
        self.reads = 0
        self.delivered: list[str] = []
        self.merges = 0
        self.loop = BoardLoop(
            fetch=self._fetch,
            deliver=self._deliver,
            merge_pass=self._merge,
            on_event=lambda kind, payload: self.events.append((kind, payload)),
        )
        reads: tuple[Callable[[], str], Callable[[], list[Hotspot]], Callable[[], str]] = (str, list, str)
        refill = idle_refill_step(self.loop, _no_board, list, reads)  # type: ignore[arg-type]
        self.loop.select_fn = _refilling(refill)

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


def test_a_refill_that_raises_in_one_look_writes_one_record_and_the_next_look_comes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC1: the refill failing in one look is one record naming the refill and its error."""
    _broken_refill(monkeypatch, ValueError(REFILL_FAULT))
    run = _Run()

    run.run(looks=1)
    assert run.failures() == [{"stage": "refill", "error": REFILL_FAULT}]

    monkeypatch.setattr(groom_refill, "free_ready", FREE_READY)  # the fault is gone; the next look is clean
    run.run(looks=1)

    assert run.failures() == [{"stage": "refill", "error": REFILL_FAULT}]
    assert run.reads == 2  # the next look came


def test_a_refill_that_raises_in_every_look_leaves_picking_and_merging_as_they_were(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC2: three looks with a failing refill pick and merge exactly as three looks with a working one."""
    without_fault = _work_done(_Run(), looks=3)

    _broken_refill(monkeypatch, ValueError(REFILL_FAULT))
    run = _Run()
    with_fault = _work_done(run, looks=3)

    assert with_fault == without_fault == (3, ["1", "2", "3"], 3)
    assert [failure["stage"] for failure in run.failures()] == ["refill"] * 3


def test_an_interrupt_out_of_the_refill_still_ends_the_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC3: the guard catches ordinary faults only, so Ctrl-C inside the refill still stops the loop."""
    _broken_refill(monkeypatch, KeyboardInterrupt())
    run = _Run()

    with pytest.raises(KeyboardInterrupt):
        run.run(looks=2)

    assert run.failures() == []
    assert run.delivered == []


def test_the_fault_comes_out_of_the_refill_itself_and_only_the_loop_guards_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC3: the step itself lets the fault go up, so without the loop's guard the look would lose it."""
    _broken_refill(monkeypatch, ValueError(REFILL_FAULT))
    step = groom_refill.RefillStep(
        source=lambda _epics: groom_refill.Drafted(),
        file_issue=lambda _candidate: "",
        emit=lambda _kind, _payload: None,
        lanes=lambda: 1,
    )
    issues: Sequence[BoardIssue] = [_slice("1")]

    with pytest.raises(ValueError, match=REFILL_FAULT):
        step(issues)
