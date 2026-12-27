"""The report of where the stored backlog and the tracker's open issues differ (issue #5125).

Step 2 of the own-backlog plan (epic #4283) needs a report of every
difference between the two copies before step 3 may start. The function
reads no tracker and no disk, so each case runs against a stub store that
only hands back the tasks it was given.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.backlog.differences import (
    ONLY_IN_STORE,
    ONLY_IN_TRACKER,
    UNKNOWN,
    Difference,
    differences,
)
from dev_org.backlog.fill import StoredIssue, task_for

if TYPE_CHECKING:
    from datetime import datetime

    from dev_org.state.models import BacklogChange, BacklogTask

NUMBER = 5125


class StubStore:
    """A backlog store that only lists the tasks it was given and counts every write."""

    def __init__(self, *tasks: BacklogTask) -> None:
        self._tasks = list(tasks)
        self.writes: list[str] = []

    def save_backlog_task(self, task: BacklogTask, *, by: str, at: datetime) -> BacklogChange | None:
        self.writes.append(f"{task.id} by {by} at {at}")
        return None

    def get_backlog_task(self, task_id: str) -> BacklogTask | None:
        return next((task for task in self._tasks if task.id == task_id), None)

    def all_backlog_tasks(self) -> list[BacklogTask]:
        return list(self._tasks)

    def backlog_changes(self) -> list[BacklogChange]:
        return []


def _issue(number: int = NUMBER) -> StoredIssue:
    return StoredIssue(
        number=number,
        title="Compare the copies",
        text="The whole text.",
        labels=("prio:2", "type:delivery"),
        dependencies=("t-GH-1",),
    )


def test_each_differing_field_is_one_difference_naming_issue_and_field() -> None:
    """Title, text, priority, status, labels and dependencies each give one difference."""
    issue = _issue()
    changed = task_for(issue).model_copy(
        update={
            "title": "Old title",
            "text": "Old text.",
            "priority": "P0",
            "status": "closed",
            "labels": ["prio:1"],
            "dependencies": ["t-GH-2"],
        }
    )
    store = StubStore(changed)
    found = differences([issue], store)
    assert store.writes == []
    assert found != UNKNOWN
    assert [(d.number, d.field) for d in found] == [
        (NUMBER, "title"),
        (NUMBER, "text"),
        (NUMBER, "priority"),
        (NUMBER, "status"),
        (NUMBER, "labels"),
        (NUMBER, "dependencies"),
    ]
    assert found[0] == Difference(NUMBER, "title", tracker="Compare the copies", stored="Old title")


def test_a_task_in_only_one_copy_is_a_difference() -> None:
    """An issue not stored, and a stored open task not among the issues, are both named."""
    stored_only = task_for(_issue(7))
    found = differences([_issue()], StubStore(stored_only))
    assert found == [
        Difference(NUMBER, ONLY_IN_TRACKER, tracker="Compare the copies"),
        Difference(7, ONLY_IN_STORE, stored="Compare the copies"),
    ]


def test_a_closed_stored_task_is_not_missing_from_the_open_issues() -> None:
    """Only an open stored task is expected among the open issues."""
    closed = task_for(_issue(7)).model_copy(update={"status": "closed"})
    assert differences([_issue()], StubStore(task_for(_issue()), closed)) == []


def test_agreeing_copies_give_an_empty_list() -> None:
    """When every field agrees the report is empty, whatever the order of labels."""
    issue = _issue()
    stored = task_for(issue).model_copy(update={"labels": ["type:delivery", "prio:2"]})
    assert differences([issue], StubStore(stored)) == []


def test_unread_issues_give_unknown_never_an_empty_list() -> None:
    """An unread tracker is not shown as one that agrees (BOX-R6)."""
    assert differences(None, StubStore()) == UNKNOWN
    assert differences(None, StubStore(task_for(_issue()))) == "unknown"
