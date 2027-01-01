"""A report lists where the stored backlog and GitHub differ (issue #5125).

Step 2 of the own-backlog plan (epic #4283) says a report lists every
difference between the open issues and the stored tasks. These tests hand
``dev_org.foundation.archive.backlog.differences`` the issues and a stub store, as the caller
would, and check each case of the issue's acceptance criteria.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.foundation.archive.backlog import differences as differences_module
from dev_org.foundation.archive.backlog.differences import (
    FIELDS,
    UNKNOWN,
    WHOLE_TASK,
    Difference,
    differences,
)
from dev_org.foundation.archive.backlog.fill import StoredIssue, task_for

if TYPE_CHECKING:
    from datetime import datetime

    from dev_org.foundation.state.models import BacklogChange, BacklogTask


class _StubStore:
    """A backlog store that only hands back the tasks it was given."""

    def __init__(self, *tasks: BacklogTask) -> None:
        self._tasks = list(tasks)
        #: Every save asked of the store; the comparison must ask none.
        self.saves: list[tuple[BacklogTask, str, datetime]] = []

    def all_backlog_tasks(self) -> list[BacklogTask]:
        return sorted(self._tasks, key=lambda task: task.id)

    def get_backlog_task(self, task_id: str) -> BacklogTask | None:
        return next((task for task in self._tasks if task.id == task_id), None)

    def save_backlog_task(self, task: BacklogTask, *, by: str, at: datetime) -> BacklogChange | None:
        self.saves.append((task, by, at))
        return None

    def backlog_changes(self) -> list[BacklogChange]:
        return []


ISSUE = StoredIssue(
    number=5125,
    title="List the differences",
    text="The whole text.",
    labels=("prio:2", "type:delivery"),
    dependencies=("t-GH-4439",),
)


def _changed(**fields: object) -> BacklogTask:
    return task_for(ISSUE).model_copy(update=fields)


def test_each_field_that_differs_gives_one_difference_naming_issue_and_field() -> None:
    """Title, text, priority, status, labels and dependencies each give their own difference."""
    stored = _changed(
        title="Old title",
        text="Old text.",
        priority="P0",
        status="open",
        labels=["type:delivery"],
        dependencies=["t-GH-1"],
    )
    found = differences([ISSUE], _StubStore(stored))
    assert found != UNKNOWN
    assert [(d.number, d.field) for d in found] == [
        (5125, "title"),
        (5125, "text"),
        (5125, "priority"),
        (5125, "labels"),
        (5125, "dependencies"),
    ]
    assert found[0] == Difference(5125, "title", "List the differences", "Old title")


def test_a_stored_closed_task_whose_issue_is_open_differs_in_status() -> None:
    """An issue read open whose stored task is closed gives one status difference."""
    found = differences([ISSUE], _StubStore(_changed(status="closed")))
    assert found == [Difference(5125, "status", "open", "closed")]


def test_a_stored_closed_task_whose_issue_is_not_read_is_no_difference() -> None:
    """A closed task matches an issue that is no longer among the open ones."""
    assert differences([], _StubStore(_changed(status="closed"))) == []
    assert "status" in FIELDS


def test_a_task_in_only_one_copy_is_a_difference() -> None:
    """An open issue with no stored task, and a stored open task with no open issue, are both listed."""
    other = task_for(StoredIssue(number=9, title="Only stored"))
    found = differences([ISSUE], _StubStore(other))
    assert found != UNKNOWN
    assert [(d.number, d.field) for d in found] == [(9, WHOLE_TASK), (5125, WHOLE_TASK)]
    assert found[0].on_github is None
    assert found[1].stored is None


def test_two_copies_that_agree_give_an_empty_list() -> None:
    """The same task in both copies, labels and dependencies in any order, gives no difference."""
    store = _StubStore(_changed(labels=["type:delivery", "prio:2"]))
    assert differences([ISSUE], store) == []
    assert store.saves == []


def test_issues_that_could_not_be_read_give_unknown_never_an_empty_list() -> None:
    """A failed read is unknown, even when the store is empty too."""
    assert differences(None, _StubStore()) == UNKNOWN
    assert differences(None, _StubStore(task_for(ISSUE))) == UNKNOWN


def _imported_modules() -> set[str]:
    """Every module the comparison's own source imports, by its full name."""
    tree = ast.parse(Path(differences_module.__file__).read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
    return names


def test_the_comparison_imports_no_tracker_and_no_disk() -> None:
    """Criterion 3: the module imports only the fill, the store's types and the standard typing helpers."""
    allowed = {
        "__future__",
        "collections.abc",
        "dataclasses",
        "typing",
        "dev_org.foundation.archive.backlog.fill",
        "dev_org.foundation.state.models",
        "dev_org.foundation.state.store",
    }
    assert _imported_modules() <= allowed


def test_the_comparison_only_reads_the_store_it_is_handed() -> None:
    """Comparing two copies that differ asks the stub store for no save."""
    store = _StubStore(_changed(title="Old title"), task_for(StoredIssue(number=9, title="Only stored")))
    found = differences([ISSUE], store)
    assert found != UNKNOWN
    assert store.saves == []


def test_an_empty_read_of_a_full_store_lists_every_stored_task() -> None:
    """No open issues read is not unknown: each stored open task is then only in the store."""
    found = differences([], _StubStore(task_for(ISSUE)))
    assert found == [Difference(5125, WHOLE_TASK, None, task_for(ISSUE))]
