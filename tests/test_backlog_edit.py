"""An agent edits a task with ``dev-org backlog edit`` (issue #4667).

The edit writes the changed fields to the board through its contract and
saves the stored task, so the store keeps one change row naming the fields
and the author. An unknown number or an inbox issue is refused, and an edit
that changes nothing writes nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from dev_org.backlog.edit import Edit, EditRefusedError, Stamp, edit_task
from dev_org.backlog.fill import StoredIssue, fill
from dev_org.state import InMemoryStore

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
