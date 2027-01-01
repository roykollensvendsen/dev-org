"""An agent edits a task with ``dev-org backlog edit`` (issue #4667).

The edit writes the changed fields to the board through its contract and
saves the stored task, so the store keeps one change row naming the fields
and the author. An unknown number or an inbox issue is refused, and an edit
that changes nothing writes nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.entries.cli import backlog, durable_store
from dev_org.foundation.archive.backlog.edit import Edit, EditRefusedError, Stamp, edit_task
from dev_org.foundation.archive.backlog.fill import StoredIssue, fill
from dev_org.foundation.state import InMemoryStore
from dev_org.model.board.board import BoardIssue
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    from pathlib import Path

DAY = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
NUMBER = 4667
AGENT = Stamp("agent", DAY)


class FakeBoard:
    """A board that records each ``update_issue`` call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.calls.append((external_id, fields))


def _store() -> InMemoryStore:
    store = InMemoryStore()
    labels = ("prio:2", "type:delivery")
    issue = StoredIssue(number=NUMBER, title="Edit a task", text="Old text.", labels=labels)
    fill(store, [issue], at=DAY)
    return store


def test_edit_changes_the_board_and_keeps_one_change_row_with_the_author() -> None:
    store, board = _store(), FakeBoard()
    before = len(store.backlog_changes())
    edit = Edit(NUMBER, title="Edit a task well", text="New text.", priority="P0", add_labels=("lane:cli",))

    change = edit_task(store, board, edit, Stamp("t-GH-4667-session", DAY))

    assert board.calls == [
        (
            str(NUMBER),
            {
                "title": "Edit a task well",
                "body": "New text.",
                "labels": ["lane:cli", "prio:1", "type:delivery"],
            },
        )
    ]
    rows = store.backlog_changes()[before:]
    assert rows == [change]
    assert change is not None
    assert change.changed_by == "t-GH-4667-session"
    assert set(change.changed) == {"title", "text", "labels", "priority"}
    task = store.get_backlog_task(f"t-GH-{NUMBER}")
    assert task is not None
    assert task.priority == "P0"


def test_removing_a_label_sends_only_the_labels() -> None:
    store, board = _store(), FakeBoard()

    edit_task(store, board, Edit(NUMBER, remove_labels=("type:delivery",)), AGENT)

    assert board.calls == [(str(NUMBER), {"labels": ["prio:2"]})]


def test_unknown_number_and_inbox_issue_are_refused_and_nothing_changes() -> None:
    store, board = _store(), FakeBoard()
    before = store.backlog_changes()

    with pytest.raises(EditRefusedError, match="holds no task"):
        edit_task(store, board, Edit(1, title="x"), AGENT)
    with pytest.raises(EditRefusedError, match="inbox"):
        edit_task(store, board, Edit(NUMBER, title="x"), AGENT, in_inbox=True)

    assert board.calls == []
    assert store.backlog_changes() == before


def test_edit_that_changes_nothing_writes_no_row_and_makes_no_board_call() -> None:
    store, board = _store(), FakeBoard()
    before = store.backlog_changes()
    same = Edit(NUMBER, title="Edit a task", text="Old text.", priority="P1", add_labels=("type:delivery",))

    assert edit_task(store, board, same, AGENT) is None

    assert board.calls == []
    assert store.backlog_changes() == before


# -- the command: dev-org backlog edit N, through the real parser ------------


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch) -> tuple[InMemoryStore, FakeBoard, list[BoardIssue]]:
    """The command's store, board and open issues, swapped for doubles."""
    store, board = _store(), FakeBoard()
    issues = [BoardIssue(external_id=str(NUMBER), title="Edit a task"), _outsider()]
    monkeypatch.setattr(durable_store, "open_store", lambda **_: store)
    monkeypatch.setattr(board_wiring, "show_board", lambda _repo: board)
    monkeypatch.setattr(backlog, "_open_issues", lambda: issues)
    return store, board, issues


def _outsider() -> BoardIssue:
    return BoardIssue(external_id="9000", title="A stranger's idea", in_inbox=True)


def test_command_edits_the_task_and_names_the_author(
    wired: tuple[InMemoryStore, FakeBoard, list[BoardIssue]], capsys: pytest.CaptureFixture[str]
) -> None:
    store, board, _ = wired
    argv = ["backlog", "edit", str(NUMBER), "--priority", "P0", "--add-label", "lane:cli", "--by", "agent-7"]

    assert cli.main(argv) == 0

    assert board.calls == [(str(NUMBER), {"labels": ["lane:cli", "prio:1", "type:delivery"]})]
    last = store.backlog_changes()[-1]
    assert (last.changed_by, set(last.changed)) == ("agent-7", {"labels", "priority"})
    assert "edited by agent-7" in capsys.readouterr().out


def test_command_refuses_an_inbox_issue_with_the_reason(
    wired: tuple[InMemoryStore, FakeBoard, list[BoardIssue]], capsys: pytest.CaptureFixture[str]
) -> None:
    store, board, _ = wired
    before = store.backlog_changes()

    assert cli.main(["backlog", "edit", "9000", "--title", "Mine now"]) == 1

    assert "inbox" in capsys.readouterr().err
    assert board.calls == []
    assert store.backlog_changes() == before


def test_command_refuses_a_number_the_store_lacks_with_the_reason(
    wired: tuple[InMemoryStore, FakeBoard, list[BoardIssue]], capsys: pytest.CaptureFixture[str]
) -> None:
    store, board, _ = wired
    before = store.backlog_changes()

    assert cli.main(["backlog", "edit", "1", "--title", "Nobody's task"]) == 1

    assert "holds no task" in capsys.readouterr().err
    assert board.calls == []
    assert store.backlog_changes() == before


def test_command_edit_that_changes_nothing_writes_no_row_and_calls_no_board(
    wired: tuple[InMemoryStore, FakeBoard, list[BoardIssue]], capsys: pytest.CaptureFixture[str]
) -> None:
    store, board, _ = wired
    before = store.backlog_changes()

    assert cli.main(["backlog", "edit", str(NUMBER), "--title", "Edit a task", "--priority", "P1"]) == 0

    assert "nothing was changed" in capsys.readouterr().out
    assert board.calls == []
    assert store.backlog_changes() == before


def test_command_reads_the_new_text_from_a_file(
    wired: tuple[InMemoryStore, FakeBoard, list[BoardIssue]], tmp_path: Path
) -> None:
    _, board, _ = wired
    body = tmp_path / "body.md"
    body.write_text("Fresh text.", encoding="utf-8")

    assert cli.main(["backlog", "edit", str(NUMBER), "--body-file", str(body)]) == 0

    assert board.calls == [(str(NUMBER), {"body": "Fresh text."})]
