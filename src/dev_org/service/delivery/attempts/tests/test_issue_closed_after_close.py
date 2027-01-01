"""``issue.closed`` is written only after the issue is closed and moved to done (issue #6021).

DEL-R4: a merged complete pull request's issue is closed by dev-org if the
merge left it open, then moved to done on the board, and only then is
``issue.closed`` written. A failed close writes nothing and the next look
tries again; a draft or partial pull request never closes its issue.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.foundation.state.created_things import CreatedThings
from dev_org.service.delivery.attempts.finish import advance_checking
from dev_org.service.delivery.attempts.steps import SeamedLook

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Sequence

    from dev_org.service.delivery.attempts.steps import Seams

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)


class CloseFailedError(Exception):
    """The board refused to close the issue."""


class FakeBoard:
    """A board whose issue starts open and that notes each step in a shared list."""

    def __init__(self, steps: list[str], *, refuse_close: bool = False) -> None:
        """One open issue; ``refuse_close`` makes every close fail."""
        self.steps = steps
        self.refuse_close = refuse_close
        self.state = "OPEN"

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue with its state."""
        return {"external_id": external_id, "state": self.state}

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Close the issue, or refuse to."""
        if self.refuse_close:
            raise CloseFailedError(external_id)
        self.state = str(fields.get("state") or self.state)
        self.steps.append(f"state:{self.state}")

    def card_column(self, _number: int) -> str:
        """The card stands in no column yet."""
        return ""

    def write_card(self, _number: int, column: str, _now: str) -> None:
        """Move the card."""
        self.steps.append(f"card:{column}")


class FakeGitHub:
    """A pull request with green checks, shaped by its draft flag and labels."""

    def __init__(self, steps: list[str], *, draft: bool = False, labels: Sequence[str] = ()) -> None:
        """One pull request, merged at most once."""
        self.steps = steps
        self.record: dict[str, object] = {"isDraft": draft, "labels": list(labels)}

    def read_checks(self, _number: str) -> list[dict[str, object]]:
        """Every check green."""
        return [{"name": "tests", "conclusion": "SUCCESS"}]

    def read_pr(self, _number: str) -> dict[str, object]:
        """The pull request's record."""
        return self.record

    def branch_protection(self) -> dict[str, object]:
        """Nothing protected."""
        return {"protected_paths": []}

    def pr_files(self, _number: str) -> list[str]:
        """One ordinary file."""
        return ["src/app.py"]

    def merge_pr(self, _number: str) -> str:
        """Merge, noting it."""
        self.steps.append("merge")
        return "abc123"

    def delete_remote_branch(self, _branch: str) -> str | None:
        """Nothing to delete here."""
        return None


def _look(tmp_path: pathlib.Path, steps: list[str]) -> SeamedLook:
    """A look whose log writer notes each record's kind in the shared list."""

    def emit(event_type: str, _payload: dict[str, object], **_fields: object) -> None:
        steps.append(f"record:{event_type}")

    seams = cast("Seams", None)
    created = CreatedThings(tmp_path)
    return SeamedLook(seams=seams, workspace=None, now=NOW, emit=emit, found=[], created=created)


def _state() -> dict[str, Any]:
    """An attempt whose pull request waits for its checks."""
    return {"phase": "checking", "pr": "41", "attempt": 1, "started_at": "2026-12-30T11:00:00+00:00"}


def _check(state: dict[str, Any], tmp_path: pathlib.Path, board: FakeBoard, github: FakeGitHub) -> None:
    """One look at the waiting pull request."""
    advance_checking(
        "7", state, _look(tmp_path, board.steps), board=cast("Any", board), github=cast("Any", github)
    )


def test_a_merge_that_left_its_issue_open_closes_then_moves_to_done_then_records(
    tmp_path: pathlib.Path,
) -> None:
    """AC1: close, then the card to done, then ``issue.closed``, in that order."""
    steps: list[str] = []
    board = FakeBoard(steps)
    _check(_state(), tmp_path, board, FakeGitHub(steps))
    after_merge = steps[steps.index("record:pr.merged") + 1 :]
    assert after_merge[:3] == ["state:CLOSED", "card:Done", "record:issue.closed"]
    assert board.state == "CLOSED"


def test_a_failed_close_writes_no_record_and_the_next_look_tries_again(tmp_path: pathlib.Path) -> None:
    """AC2: no ``issue.closed`` after a failed close; the next look closes without merging again."""
    steps: list[str] = []
    board = FakeBoard(steps, refuse_close=True)
    github = FakeGitHub(steps)
    state = _state()
    with pytest.raises(CloseFailedError):
        _check(state, tmp_path, board, github)
    assert "record:issue.closed" not in steps
    assert "card:Done" not in steps
    board.refuse_close = False
    _check(state, tmp_path, board, github)
    assert steps.count("merge") == 1
    assert steps[-4:-1] == ["state:CLOSED", "card:Done", "record:issue.closed"]
    assert state["phase"] == "done"


@pytest.mark.parametrize(
    ("draft", "labels"),
    [pytest.param(True, (), id="draft"), pytest.param(False, ("partial",), id="partial")],
)
def test_a_draft_or_partial_pull_request_never_closes_its_issue(
    tmp_path: pathlib.Path, *, draft: bool, labels: tuple[str, ...]
) -> None:
    """AC3: a draft or partial pull request is neither merged nor closes its issue."""
    steps: list[str] = []
    board = FakeBoard(steps)
    state = _state()
    _check(state, tmp_path, board, FakeGitHub(steps, draft=draft, labels=labels))
    assert board.state == "OPEN"
    assert [step for step in steps if step in {"merge", "state:CLOSED", "record:issue.closed"}] == []
    assert state["phase"] == "checking"
