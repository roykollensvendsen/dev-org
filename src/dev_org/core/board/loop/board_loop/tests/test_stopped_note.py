"""The board loop asks for a person once when an issue's attempts are spent (issue #2799, BOARD-R23).

``test_stopped_note_posted.py`` proves the note one attempt at a time. Here the
real :class:`BoardLoop` picks and delivers, and every loop is a new one, as after
a restart, so nothing but the repository's own record can carry the count.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.test_board_loop import issue
from tests.test_stopped_note_posted import CRASH, ISSUE, NOT_MET, REFUSED, _BrokenEngine, _Rig

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.checks import checks_handback
from dev_org.model.board.lifecycle import OUTCOME_FAILED

if TYPE_CHECKING:
    import pathlib

    from dev_org.model.board.board import BoardIssue

OTHER = "GH-2784"


class _Loops:
    """Board loops over one issue; each start is a new loop on the same repository and board."""

    def __init__(self, rig: _Rig) -> None:
        self.rig = rig
        self.events: list[tuple[str, dict[str, object]]] = []
        self.delivered: list[str] = []

    def _deliver(self, chosen: BoardIssue) -> object:
        """The real delivery with a broken engine; the other issue simply succeeds."""
        self.delivered.append(chosen.external_id)
        if chosen.external_id == OTHER:
            return "delivered"
        return self.rig.deliver(_BrokenEngine())

    def start(self, *others: BoardIssue, labels: tuple[str, ...] = ()) -> BoardLoop:
        """A restarted loop, which sees the issue with these labels."""
        board = [issue(ISSUE, labels=labels), *others]
        return BoardLoop(
            fetch=lambda: board,
            deliver=self._deliver,
            on_event=lambda kind, payload: self.events.append((kind, payload)),
        )

    def fail(self, times: int) -> None:
        """Fail this many attempts on the issue, with a restart before each."""
        for _ in range(times):
            chosen = self.start().run_once()
            assert chosen is not None
            assert chosen.external_id == ISSUE


@pytest.fixture
def loops(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> _Loops:
    """A fresh issue; no attempt gets a second engine turn for its red check."""
    monkeypatch.setattr(checks_handback, "worth_a_turn", lambda **_: False)
    return _Loops(_Rig(tmp_path, monkeypatch))


def test_a_restarted_loop_writes_no_second_note_for_the_same_three_failures(loops: _Loops) -> None:
    """AC1: the third failure in a row writes one note that names it, and a restart adds none."""
    loops.fail(3)
    board = loops.rig.board
    [note] = board.notes()
    text = " ".join(note.split())
    assert "failed 3 of 3 attempts" in text
    assert "The last one ended while the engine was working." in text
    assert CRASH not in text

    # The note's own label keeps the issue from a restarted loop.
    assert loops.start(labels=tuple(board.labels())).run_once() is None
    assert len(loops.delivered) == 3

    # Even when a person takes the label off, one more failure is not a new stop.
    loops.fail(1)
    assert board.notes() == [note]


def test_the_loop_writes_no_note_while_attempts_are_left(loops: _Loops) -> None:
    """AC2: after two failures a third attempt is still allowed, so nobody is asked."""
    loops.fail(2)
    assert loops.rig.board.comments == []
    assert loops.rig.board.labels() == []


def test_the_loop_writes_no_note_while_a_pull_request_is_open(loops: _Loops) -> None:
    """AC2: an earlier attempt's draft is still open at the third failure."""
    loops.rig.opens(OUTCOME_FAILED, NOT_MET)
    loops.fail(2)
    assert len(loops.rig.board.prs) == 1
    assert loops.rig.board.notes() == []


def test_a_refused_note_is_put_on_the_trace_and_the_loop_goes_on(loops: _Loops) -> None:
    """AC2: GitHub refuses the note, and the same loop delivers the next issue."""
    loops.fail(2)
    loops.rig.board.refuses = True
    loop = loops.start(issue(OTHER, body="- src/other.py\n"))
    loop.run_once()
    loop.run_once()

    assert loops.rig.event_types()[-1] == "delivery.stopped_note_failed"
    assert loops.rig.events[-1]["payload"] == {"error": REFUSED}
    assert loops.delivered[-2:] == [ISSUE, OTHER]
    assert [kind for kind, _ in loops.events if kind in {"loop.failed", "loop.delivered"}][-2:] == [
        "loop.failed",
        "loop.delivered",
    ]
