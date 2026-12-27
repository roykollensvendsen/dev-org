"""List where dev-org's stored backlog and the tracker's open issues differ (issue #5125).

Step 2 of the own-backlog plan (docs/design/own-backlog.md, epic #4283)
fills the store from GitHub at each look while GitHub still decides, and asks
for a report of every difference between the two copies. Step 3 may start
only once that report has found none for some days. This module makes that
comparison: one :class:`Difference` per field that is not the same, and one
for a task found in only one of the two copies.

It reads no tracker and no disk itself: the caller hands in one look's open
issues and the store, as :mod:`dev_org.backlog.fill` does. When the issues
could not be read the caller passes ``None`` and gets :data:`UNKNOWN` back,
never an empty list, so an unread board is not shown as one that agrees
(BOX-R6).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal

from dev_org.backlog.fill import TRACKER, task_for

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.backlog.fill import StoredIssue
    from dev_org.state.models import BacklogTask
    from dev_org.state.store import BacklogStore

#: The answer when the open issues could not be read: never an empty list.
UNKNOWN: Final = "unknown"
#: The fields of a task the two copies must agree on, in report order.
FIELDS: Final = ("title", "text", "priority", "status", "labels", "dependencies")
#: The field named when a task is in only one of the two copies.
ONLY_IN_TRACKER: Final = "only in the tracker"
ONLY_IN_STORE: Final = "only in the store"


@dataclass(frozen=True)
class Difference:
    """One way the two copies of one task differ.

    ``field`` is one of :data:`FIELDS`, or :data:`ONLY_IN_TRACKER` or
    :data:`ONLY_IN_STORE` when the task is missing from the other copy.
    ``tracker`` and ``stored`` hold each copy's value, ``None`` when absent.
    """

    number: int
    field: str
    tracker: object = None
    stored: object = None


def differences(
    issues: Iterable[StoredIssue] | None, store: BacklogStore
) -> list[Difference] | Literal["unknown"]:
    """Every difference between one look's open issues and the stored open tasks.

    ``issues`` is ``None`` when the tracker could not be read; the answer is
    then :data:`UNKNOWN`. An empty list means the two copies agree. A stored
    task that is closed is not expected among the open issues, so only an
    open one counts as missing from the tracker.
    """
    if issues is None:
        return UNKNOWN
    stored = _stored_by_number(store)
    found: list[Difference] = []
    seen: set[int] = set()
    for issue in issues:
        seen.add(issue.number)
        found.extend(_issue_differences(issue, stored.get(issue.number)))
    found.extend(_only_in_store(stored, seen))
    return found


def _stored_by_number(store: BacklogStore) -> dict[int, BacklogTask]:
    """The stored tasks that carry a tracker number, keyed by that number."""
    by_number: dict[int, BacklogTask] = {}
    for task in store.all_backlog_tasks():
        number = task.tracker_numbers.get(TRACKER)
        if number is not None:
            by_number[number] = task
    return by_number


def _issue_differences(issue: StoredIssue, task: BacklogTask | None) -> list[Difference]:
    """How one open issue differs from its stored task, or that none is stored."""
    if task is None:
        return [Difference(issue.number, ONLY_IN_TRACKER, tracker=issue.title)]
    expected = _comparable(task_for(issue))
    actual = _comparable(task)
    return [
        Difference(issue.number, name, tracker=expected[name], stored=actual[name])
        for name in FIELDS
        if expected[name] != actual[name]
    ]


def _only_in_store(stored: dict[int, BacklogTask], seen: set[int]) -> list[Difference]:
    """A stored open task whose issue is not among the open issues read."""
    missing = [number for number, task in stored.items() if task.status == "open" and number not in seen]
    return [Difference(number, ONLY_IN_STORE, stored=stored[number].title) for number in sorted(missing)]


def _comparable(task: BacklogTask) -> dict[str, object]:
    """The task's compared fields, with labels and dependencies in a fixed order."""
    return {
        "title": task.title,
        "text": task.text,
        "priority": task.priority,
        "status": task.status,
        "labels": sorted(task.labels),
        "dependencies": sorted(task.dependencies),
    }


__all__ = ["FIELDS", "ONLY_IN_STORE", "ONLY_IN_TRACKER", "UNKNOWN", "Difference", "differences"]
