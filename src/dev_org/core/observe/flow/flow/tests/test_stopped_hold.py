"""A hold comment newer than the stop keeps a stopped issue out of its last round (issue #6156)."""

from __future__ import annotations

from pathlib import Path

from dev_org.core.plan.groom.idle_groom_round import groom_after_empty_look
from dev_org.core.plan.groom.stopped_groom import HELD_EVENT, HOLD_MARKER
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring.stopped_step import BoardStopped

BODY = "## Why\n\nA cut that cannot be done.\n\n## Acceptance criteria\n\n- [ ] 1. The cut is made.\n"
STOP = "**Needs you: stopped.** #6050 failed 3 of 3 attempts, so dev-org starts no more."
REPORT = "The engine stopped with `engine-stops-early`."
HOLD = f"The cut cannot be done: the two parts share one table.\n\n{HOLD_MARKER}"


class _Board:
    """A board that keeps the issue's comments and records every write."""

    def __init__(self, comments: list[str]) -> None:
        self.comments = comments
        self.written: list[tuple[str, object]] = []

    def issue_comments(self, external_id: str) -> list[str]:
        del external_id
        return self.comments

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id
        self.written.append(("comment", body))

    def add_issue_label(self, external_id: str, label: str) -> None:
        del external_id
        self.written.append(("add", label))

    def remove_issue_label(self, external_id: str, label: str) -> None:
        del external_id
        self.written.append(("remove", label))

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        del external_id
        self.written.append(("update", fields))


class _Stopped(BoardStopped):
    """The real adapter, with the attempt ledger written on the board's list instead of in git."""

    def __init__(self, board: _Board) -> None:
        super().__init__(lambda: board, Path())
        self.fake = board

    def allow(self, number: str, allowed: int) -> None:
        self.fake.written.append(("allow", f"{number}:{allowed}"))


class _Step:
    """The idle groom step as the loop wires it, with the stopped adapter's two ends."""

    def __init__(self, board: _Board) -> None:
        stopped = _Stopped(board)
        self.read_stopped, self.write_stopped = stopped.read_stopped, stopped.write_stopped

    def __call__(self, need: object) -> bool:
        del need
        return False


def _groom(comments: list[str]) -> tuple[list[tuple[str, object]], list[str]]:
    """Run one idle groom round over the stopped issue; return the board writes and the event kinds."""
    board = _Board(comments)
    issue = BoardIssue(
        external_id="GH-6050", title="Cut a coupling", labels=frozenset({"stopped"}), body=BODY
    )
    events: list[str] = []
    groom_after_empty_look([issue], _Step(board), lambda kind, _data: events.append(kind), lane_free=True)
    return board.written, events


def test_a_hold_newer_than_the_stop_gets_no_last_round_and_is_journaled() -> None:
    written, events = _groom([REPORT, STOP, HOLD])
    assert written == []
    assert HELD_EVENT in events
    assert "backlog.stopped_groomed" not in events


def test_a_hold_older_than_the_stop_still_gets_its_last_round() -> None:
    written, events = _groom([HOLD, REPORT, STOP])
    assert ("add", "ready") in written
    assert ("allow", "GH-6050:1") in written
    assert HELD_EVENT not in events
    assert "backlog.stopped_groomed" in events
