"""Which stored tasks differ from the open issues they copy, field by field (issue #4558).

dev-org keeps whole tasks in its own store while the tracker still decides
(docs/design/own-backlog.md, step 2). The loop may read its work from the
store only after the two have agreed for some days, so this module compares
them: :func:`task_diff` answers for one reading of the board, and
:class:`DiffRecorder` writes the two counts to the journal at each look.

An open issue the store holds no task for counts as a difference, so an empty
store never looks like one that agrees. Only what the board shows is compared:
the board gives no author, and a stored task whose issue is no longer open is
not looked at. An issue in the inbox, from outside and not yet accepted by the
owner, is no task, so it is not compared either (issue #4607).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from dev_org.model.names.labels import priority_label
from dev_org.model.slices.slice_parser import parse_issue

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from dev_org.foundation.state.models import BacklogTask
    from dev_org.foundation.state.store import BacklogStore
    from dev_org.model.board.board import BoardIssue

__all__ = ["DIFFED", "DIFF_FAILED", "SCHEMA", "DiffRecorder", "TaskDiff", "TaskDifference", "task_diff"]

#: The one JSON document a whole comparison prints as.
SCHEMA = "dev-org.task-diff.v1"

#: The journal record of one look's comparison, with its two counts.
DIFFED = "backlog.diffed"

#: The journal record of a look whose comparison could not be made.
DIFF_FAILED = "backlog.diff_failed"

#: The stored priority each priority label stands for; no single label is the lowest.
_PRIORITIES = {"prio:1": "P0", "prio:2": "P1", "prio:3": "P2"}
_LOWEST = "P2"

#: The ID of a task made from an issue, which ends in the issue's number.
_ISSUE_TASK_ID = re.compile(r"^t-GH-(\d+)$")


@dataclass(frozen=True)
class TaskDifference:
    """One open issue whose stored task differs, with the fields that do."""

    issue: int
    title: str
    #: The names of the fields that differ; empty when no task is stored.
    fields: tuple[str, ...]
    stored: bool = True

    def line(self) -> str:
        """The difference as one line for people."""
        what = f"differs in {', '.join(self.fields)}" if self.stored else "has no stored task"
        return f"#{self.issue} {what}: {self.title}"


@dataclass(frozen=True)
class TaskDiff:
    """One comparison: how many open issues were compared, and which ones differ."""

    compared: int
    differences: tuple[TaskDifference, ...]

    def counts(self) -> dict[str, object]:
        """The two counts the journal keeps: tasks compared, and tasks that differ."""
        return {"compared": self.compared, "differ": len(self.differences)}

    def document(self) -> dict[str, object]:
        """The whole comparison as one ``dev-org.task-diff.v1`` document."""
        issues = [
            {"issue": d.issue, "title": d.title, "stored": d.stored, "fields": list(d.fields)}
            for d in self.differences
        ]
        return {"schema": SCHEMA, **self.counts(), "issues": issues}

    def lines(self) -> list[str]:
        """The comparison for people: a line for each difference, or the one that says there is none."""
        if not self.differences:
            return [f"nothing differs: {self.compared} open issues compared with their stored tasks"]
        return [difference.line() for difference in self.differences]


def task_diff(issues: Iterable[BoardIssue], tasks: Sequence[BacklogTask], *, tracker: str) -> TaskDiff:
    """Compare each open issue that is a task with the one that carries its number in ``tracker``."""
    numbers = {task.id: task.tracker_numbers.get(tracker) for task in tasks}
    by_number = {number: task for task in tasks if (number := numbers[task.id]) is not None}
    numbered = _numbered_tasks(issues)
    found = [_difference(number, issue, by_number.get(number), numbers) for number, issue in numbered]
    return TaskDiff(len(numbered), tuple(one for one in found if one is not None))


def _numbered_tasks(issues: Iterable[BoardIssue]) -> list[tuple[int, BoardIssue]]:
    """The issues that are tasks, by number: one waiting in the inbox for the owner is not."""
    accepted = [issue for issue in issues if not issue.in_inbox]
    numbered = [(int(issue.external_id), issue) for issue in accepted if issue.external_id.isdigit()]
    return sorted(numbered, key=lambda pair: pair[0])


def _difference(
    number: int, issue: BoardIssue, task: BacklogTask | None, numbers: Mapping[str, int | None]
) -> TaskDifference | None:
    """How one issue's stored task differs from it, or None when the two agree."""
    if task is None:
        return TaskDifference(number, issue.title, (), stored=False)
    shown, kept = _of_issue(issue), _of_task(task, numbers)
    fields = tuple(name for name, value in shown.items() if kept[name] != value)
    return TaskDifference(number, issue.title, fields) if fields else None


def _of_issue(issue: BoardIssue) -> dict[str, Any]:
    """The compared fields as the open issue has them."""
    return {
        "title": issue.title,
        "text": issue.body,
        "priority": _PRIORITIES.get(priority_label(issue.labels) or "", _LOWEST),
        "status": "open",
        "labels": set(issue.labels),
        "dependencies": {str(number) for number in parse_issue(issue.body).depends_on},
    }


def _of_task(task: BacklogTask, numbers: Mapping[str, int | None]) -> dict[str, Any]:
    """The same fields as the stored task has them, its dependencies as issue numbers."""
    return {
        "title": task.title,
        "text": task.text,
        "priority": task.priority,
        "status": task.status,
        "labels": set(task.labels),
        "dependencies": {_issue_named(task_id, numbers) for task_id in task.dependencies},
    }


def _issue_named(task_id: str, numbers: Mapping[str, int | None]) -> str:
    """The issue number behind a task ID, or the ID itself when it names no issue."""
    number = numbers.get(task_id)
    if number is not None:
        return str(number)
    # A dependency on a closed issue may name a task the store does not hold.
    named = _ISSUE_TASK_ID.match(task_id)
    return named.group(1) if named else task_id


@dataclass(frozen=True)
class DiffRecorder:
    """Write one ``backlog.diffed`` record for each look at the board.

    It only watches: a store that cannot be read is written to the journal,
    and never stops the look. ``unreadable`` names the errors such a store
    raises, so the core never learns which database is behind it.
    """

    store: BacklogStore
    emit: Callable[[str, dict[str, object]], None]
    tracker: str
    unreadable: tuple[type[Exception], ...]

    def __call__(self, issues: Iterable[BoardIssue]) -> None:
        """Compare this look's open issues with the store and record the two counts."""
        try:
            tasks = self.store.all_backlog_tasks()
        except self.unreadable as error:
            self.emit(DIFF_FAILED, {"error": str(error)})
            return
        self.emit(DIFFED, task_diff(issues, tasks, tracker=self.tracker).counts())
