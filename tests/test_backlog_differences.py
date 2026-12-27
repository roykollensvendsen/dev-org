"""The report of where the stored backlog and GitHub's open issues differ (issue #5125).

Step 2 of the own-backlog plan (epic #4283) needs a list of every difference
between the stored tasks and one look's open issues. Each test hands in the
issues and a stub store, as the caller does: the report reads nothing itself.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.backlog.differences import FIELDS, MISSING, PRESENCE, PRESENT, UNKNOWN, Difference, differences
from dev_org.backlog.fill import StoredIssue, task_for

if TYPE_CHECKING:
    from datetime import datetime

    from dev_org.state.models import BacklogChange, BacklogTask

NUMBER = 5125


class StubStore:
    """A backlog store that hands back the tasks it was given and notes any save."""

    def __init__(self, *tasks: BacklogTask) -> None:
        self.tasks = list(tasks)
        self.saved: list[tuple[BacklogTask, str, datetime]] = []

    def save_backlog_task(self, task: BacklogTask, *, by: str, at: datetime) -> BacklogChange | None:
        self.saved.append((task, by, at))
        return None

    def get_backlog_task(self, task_id: str) -> BacklogTask | None:
        return next((task for task in self.tasks if task.id == task_id), None)

    def all_backlog_tasks(self) -> list[BacklogTask]:
        return sorted(self.tasks, key=lambda task: task.id)

    def backlog_changes(self) -> list[BacklogChange]:
        return []


def _issue(number: int = NUMBER) -> StoredIssue:
    return StoredIssue(
        number=number,
        title="Report the differences",
        text="The whole text.",
        labels=("prio:2", "type:delivery"),
        dependencies=("t-GH-4439",),
    )


def test_each_differing_field_is_one_difference_naming_issue_and_field() -> None:
    """Every field that differs gives one difference with the issue number and both values."""
    stored = task_for(_issue()).model_copy(
        update={
            "title": "Old title",
            "text": "Old text.",
            "priority": "P0",
            "status": "closed",
            "labels": ["prio:1"],
            "dependencies": [],
        }
    )
    found = differences(StubStore(stored), [_issue()])
    assert isinstance(found, list)
    assert [(item.number, item.field) for item in found] == [(NUMBER, name) for name in FIELDS]
    assert found[0] == Difference(NUMBER, "title", "Old title", "Report the differences")
    assert found[3] == Difference(NUMBER, "status", "closed", "open")


def test_a_task_in_only_one_copy_is_a_difference() -> None:
    """An open issue the store lacks, and an open stored task GitHub lacks, are both named."""
    store_only = task_for(_issue(7))
    closed_both = task_for(_issue(8)).model_copy(update={"status": "closed"})
    found = differences(StubStore(store_only, closed_both), [_issue()])
    assert found == [
        Difference(7, PRESENCE, PRESENT, MISSING),
        Difference(NUMBER, PRESENCE, MISSING, PRESENT),
    ]


def test_agreeing_copies_give_an_empty_list() -> None:
    """When every open issue matches its stored task, the report is empty."""
    found = differences(StubStore(task_for(_issue()), task_for(_issue(7))), [_issue(7), _issue()])
    assert found == []


def test_unread_issues_give_unknown_never_an_empty_list() -> None:
    """Issues that could not be read give "unknown", even with an empty store."""
    assert differences(StubStore(), None) == UNKNOWN
    assert differences(StubStore(task_for(_issue())), None) == UNKNOWN


def test_label_order_and_tasks_outside_github_are_not_differences() -> None:
    """Labels in another order agree; a stored task without a GitHub number is not compared."""
    reordered = task_for(_issue()).model_copy(update={"labels": ["type:delivery", "prio:2"]})
    own = task_for(_issue(9)).model_copy(update={"id": "t-own-1", "tracker_numbers": {}})
    assert differences(StubStore(reordered, own), [_issue()]) == []


def test_the_report_reads_only_what_it_is_handed() -> None:
    """The report takes the store and issues from its caller, and never saves to the store."""
    store = StubStore(task_for(_issue()), task_for(_issue(7)).model_copy(update={"title": "Changed"}))
    assert differences(store, iter([_issue(), _issue(7)])) == [
        Difference(7, "title", "Changed", "Report the differences")
    ]
    assert store.saved == []
