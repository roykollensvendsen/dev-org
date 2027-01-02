"""Report where the stored tasks and GitHub's open issues differ, task by task (issue #4476).

Step 3 of the own-backlog plan (docs/design/own-backlog.md) may start only
once step 2 has reported no difference between the store and GitHub for some
days. :func:`dev_org.foundation.archive.backlog.differences.differences` lists
each differing field; this module groups that list into one entry per task,
saying which side holds it, so ``dev-org backlog differences`` can print it
and exit 1 while anything differs. Like the comparison, it reads no tracker
and no disk: the caller hands in the issues and the store.

A stored task that is not open is history kept from a closed issue. It is
not drift for missing from the open issues, since the comparison only looks
at stored tasks that are still open.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from dev_org.foundation.archive.backlog.differences import WHOLE_TASK, Difference, differences

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.foundation.archive.backlog.fill import StoredIssue
    from dev_org.foundation.state.store import BacklogStore

__all__ = ["SCHEMA", "Drift", "TaskDrift", "drift"]

#: The one JSON document a whole report prints as.
SCHEMA = "dev-org.backlog-drift.v1"

#: Where a differing task is found: on GitHub only, in the store only, or on both.
Side = Literal["github", "store", "both"]


@dataclass(frozen=True)
class TaskDrift:
    """One task that differs: its issue number, where it is found, and the fields that differ."""

    issue: int
    side: Side
    #: The differing fields of a task held by both; empty for a task on one side only.
    fields: tuple[str, ...] = ()

    def line(self) -> str:
        """The difference as one line for people."""
        if self.side == "github":
            return f"#{self.issue} is open on GitHub but has no stored task"
        if self.side == "store":
            return f"#{self.issue} is stored as open but is not open on GitHub"
        return f"#{self.issue} differs in {', '.join(self.fields)}"


@dataclass(frozen=True)
class Drift:
    """One report: how many open issues were read, and each task that differs."""

    read: int
    tasks: tuple[TaskDrift, ...]

    @property
    def differs(self) -> bool:
        """Whether any task differs."""
        return bool(self.tasks)

    def document(self) -> dict[str, object]:
        """The whole report as one ``dev-org.backlog-drift.v1`` document."""
        tasks = [{"issue": one.issue, "side": one.side, "fields": list(one.fields)} for one in self.tasks]
        return {"schema": SCHEMA, "read": self.read, "differ": len(self.tasks), "tasks": tasks}

    def lines(self) -> list[str]:
        """The report for people: a line for each task that differs, or one that says none does."""
        if not self.tasks:
            return [f"no difference: {self.read} open issues agree with the stored tasks"]
        return [one.line() for one in self.tasks]


def drift(issues: Iterable[StoredIssue], store: BacklogStore) -> Drift:
    """Compare the open ``issues`` with the store's tasks and group the differences by task."""
    read = list(issues)
    found = differences(read, store)
    rows = found if isinstance(found, list) else []
    numbers = sorted({row.number for row in rows})
    return Drift(len(read), tuple(_task_drift(number, rows) for number in numbers))


def _task_drift(number: int, rows: list[Difference]) -> TaskDrift:
    """The one entry for a task, from the differences that name its number."""
    own = [row for row in rows if row.number == number]
    whole = next((row for row in own if row.field == WHOLE_TASK), None)
    if whole is None:
        return TaskDrift(number, "both", tuple(row.field for row in own))
    return TaskDrift(number, "store" if whole.on_github is None else "github")
