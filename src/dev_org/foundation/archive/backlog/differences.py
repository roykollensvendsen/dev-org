"""List every difference between one look's open issues and the stored backlog (issue #5125).

Step 2 of the own-backlog plan (docs/design/own-backlog.md, epic #4283) fills
the store from GitHub at each look, and says a report lists every difference
between the two copies. Step 3 may start only once that report has found
none for some days. This module makes the list: one difference per field that
is not the same, and one for a task found in only one of the two copies.

It reads no tracker and no disk: the caller hands in the issues and the
store, as :mod:`dev_org.foundation.archive.backlog.fill` does. Issues that could not be read are
handed in as None, and the answer is then :data:`UNKNOWN`, never an empty
list, so a failed read never looks like two copies that agree (BOX-R6).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from dev_org.foundation.archive.backlog.fill import TRACKER, StoredIssue, task_for

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.foundation.state.models import BacklogTask
    from dev_org.foundation.state.store import BacklogStore

#: The answer when the open issues could not be read.
UNKNOWN: Literal["unknown"] = "unknown"
#: The fields compared, in the order a difference is listed.
FIELDS = ("title", "text", "priority", "status", "labels", "dependencies")
#: The field a difference names when the whole task is in only one copy.
WHOLE_TASK = "task"
#: Fields whose order carries no meaning, so they are compared as sets.
_UNORDERED = frozenset({"labels", "dependencies"})


@dataclass(frozen=True)
class Difference:
    """One field of one issue that is not the same in the two copies.

    ``on_github`` and ``stored`` hold the field's value in each copy. For a
    task in only one copy, ``field`` is :data:`WHOLE_TASK` and the side that
    lacks it holds None.
    """

    number: int
    field: str
    on_github: object
    stored: object


def differences(
    issues: Iterable[StoredIssue] | None, store: BacklogStore
) -> list[Difference] | Literal["unknown"]:
    """Every difference between the open ``issues`` and the store's open tasks.

    None for ``issues`` means the read failed, and gives :data:`UNKNOWN`. An
    empty list means the two copies agree. A stored task that is not open is
    listed only when its issue was read open, as a difference in status.
    """
    if issues is None:
        return UNKNOWN
    read = {issue.number: issue for issue in issues}
    stored = _tasks_by_number(store)
    open_stored = {number for number, task in stored.items() if task.status == "open"}
    found: list[Difference] = []
    for number in sorted(read.keys() | open_stored):
        found.extend(_differences_of(number, read.get(number), stored.get(number)))
    return found


def _tasks_by_number(store: BacklogStore) -> dict[int, BacklogTask]:
    """The store's tasks that carry a tracker number, by that number."""
    tasks: dict[int, BacklogTask] = {}
    for task in store.all_backlog_tasks():
        number = task.tracker_numbers.get(TRACKER)
        if number is not None:
            tasks[number] = task
    return tasks


def _differences_of(number: int, issue: StoredIssue | None, task: BacklogTask | None) -> list[Difference]:
    """The differences of one issue number: the whole task, or each field that differs."""
    if issue is None:
        return [Difference(number, WHOLE_TASK, None, task)]
    if task is None:
        return [Difference(number, WHOLE_TASK, issue, None)]
    expected = task_for(issue)
    return [
        Difference(number, name, getattr(expected, name), getattr(task, name))
        for name in FIELDS
        if not _same(name, getattr(expected, name), getattr(task, name))
    ]


def _same(name: str, on_github: object, stored: object) -> bool:
    """Whether one field holds the same value in both copies."""
    if name in _UNORDERED and isinstance(on_github, list) and isinstance(stored, list):
        return set(on_github) == set(stored)
    return on_github == stored


__all__ = ["FIELDS", "UNKNOWN", "WHOLE_TASK", "Difference", "differences"]
