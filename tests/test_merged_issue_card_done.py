"""A merged delivery moves its issue's card to Done before ``issue.closed`` (issue #6062).

DEL-R4 and BOARD-R21: after a complete pull request merges, the issue's
card reads ``Done`` before ``issue.closed`` is written. A board that cannot
be written holds the record back and the next look moves the card again;
a card already in ``Done`` gets no second write. The board here is the real
board folder, with its writes noted in order beside the log's records.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.adapters.gateway.board_dir import BoardDirAdapter, BoardDirError
from dev_org.adapters.gateway.clock import Clock
from dev_org.foundation.state.created_things import CreatedThings
from dev_org.service.delivery.attempts.finish import advance_checking
from dev_org.service.delivery.attempts.steps import SeamedLook

if TYPE_CHECKING:
    import pathlib

    from dev_org.service.delivery.attempts.steps import Seams

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
ISSUE = 7


class NotedBoard(BoardDirAdapter):
    """The board folder, noting each card write in a shared list; it can refuse them."""

    def __init__(self, directory: pathlib.Path, steps: list[str]) -> None:
        """A board folder whose card writes are noted in ``steps``."""
        super().__init__(directory, Clock({}))
        self.steps = steps
        self.refuse = False

    def write_card(self, number: int, column: str, now: str) -> None:
        """Move the card, or fail the way a broken board folder does."""
        if self.refuse:
            msg = "the board file cannot be written"
            raise BoardDirError(msg)
        super().write_card(number, column, now)
        self.steps.append(f"card:{column}")


class GreenGitHub:
    """One complete pull request with every check green."""

    def read_checks(self, _number: str) -> list[dict[str, object]]:
        """Every check green."""
        return [{"name": "tests", "conclusion": "SUCCESS"}]

    def read_pr(self, _number: str) -> dict[str, object]:
        """A complete pull request."""
        return {"isDraft": False, "labels": []}

    def branch_protection(self) -> dict[str, object]:
        """Nothing protected."""
        return {"protected_paths": []}

    def pr_files(self, _number: str) -> list[str]:
        """One ordinary file."""
        return ["src/app.py"]

    def merge_pr(self, _number: str) -> str:
        """The merge commit."""
        return "abc123"

    def delete_remote_branch(self, _branch: str) -> str | None:
        """Nothing to delete here."""
        return None


def _board(tmp_path: pathlib.Path, steps: list[str], column: str) -> NotedBoard:
    """A board folder with one open issue whose card stands in ``column``."""
    directory = tmp_path / "board"
    (directory / "issues").mkdir(parents=True)
    (directory / "issues" / f"{ISSUE}.json").write_text(json.dumps({"number": ISSUE, "state": "OPEN"}))
    cards = [{"number": ISSUE, "column": column, "now": ""}]
    (directory / "project.json").write_text(json.dumps({"project": "o/p", "stamp": None, "cards": cards}))
    return NotedBoard(directory, steps)


def _look(tmp_path: pathlib.Path, steps: list[str]) -> SeamedLook:
    """A look whose log writer notes each record's kind in the shared list."""

    def emit(event_type: str, _payload: dict[str, object], **_fields: object) -> None:
        steps.append(f"record:{event_type}")

    return SeamedLook(
        seams=cast("Seams", None),
        workspace=None,
        now=NOW,
        emit=emit,
        found=[],
        created=CreatedThings(tmp_path),
    )


def _check(state: dict[str, Any], tmp_path: pathlib.Path, board: NotedBoard) -> None:
    """One look at the waiting pull request."""
    advance_checking(
        str(ISSUE),
        state,
        _look(tmp_path, board.steps),
        board=cast("Any", board),
        github=cast("Any", GreenGitHub()),
    )


def _state() -> dict[str, Any]:
    """An attempt whose pull request waits for its checks."""
    return {"phase": "checking", "pr": "41", "attempt": 1, "started_at": "2026-12-30T11:00:00+00:00"}


def test_the_card_reads_done_before_issue_closed_is_written(tmp_path: pathlib.Path) -> None:
    """AC1: the card moves to ``Done`` on the board, and only then is ``issue.closed`` written."""
    steps: list[str] = []
    board = _board(tmp_path, steps, "Checking")
    _check(_state(), tmp_path, board)
    assert steps.index("card:Done") < steps.index("record:issue.closed")
    assert board.card_column(ISSUE) == "Done"


def test_a_board_that_cannot_be_written_holds_the_record_and_the_next_look_moves_again(
    tmp_path: pathlib.Path,
) -> None:
    """AC2: a failed card write writes no ``issue.closed``; the next look moves the card and records."""
    steps: list[str] = []
    board = _board(tmp_path, steps, "Checking")
    board.refuse = True
    state = _state()
    with pytest.raises(BoardDirError):
        _check(state, tmp_path, board)
    assert "record:issue.closed" not in steps
    assert board.card_column(ISSUE) == "Checking"
    board.refuse = False
    _check(state, tmp_path, board)
    assert steps.count("record:pr.merged") == 1
    assert steps.index("card:Done") < steps.index("record:issue.closed")
    assert state["phase"] == "done"


def test_a_card_already_in_done_gets_no_second_write(tmp_path: pathlib.Path) -> None:
    """AC3: a card GitHub's own workflow moved to ``Done`` is not written again."""
    steps: list[str] = []
    board = _board(tmp_path, steps, "Done")
    _check(_state(), tmp_path, board)
    assert "card:Done" not in steps
    assert "record:issue.closed" in steps
    assert not board.writes_path.exists() or '"card"' not in board.writes_path.read_text()


def test_a_board_folder_without_the_card_reads_no_column(tmp_path: pathlib.Path) -> None:
    """An issue with no card stands in no column, so its card is written."""
    board = BoardDirAdapter(tmp_path / "empty", Clock({}))
    assert board.card_column(ISSUE) == ""
