"""List where the stored backlog and GitHub's open issues differ (issue #5125).

Step 2 of the own-backlog plan (docs/design/own-backlog.md, epic #4283) fills
the store from GitHub at each look while GitHub still decides, and asks for a
report of every difference between the two copies; step 3 may start only once
that report has stayed empty for some days. This module makes the report.

It reads no tracker and no disk itself: the caller hands in the open issues
of one look and the store, as :mod:`dev_org.backlog.fill` does. Issues that
could not be read are handed in as ``None`` and give :data:`UNKNOWN`, never an
empty list, so a failed read is never shown as agreement (BOX-R6).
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

#: The answer when the issues could not be read: the two copies are not known to agree.
UNKNOWN: Final = "unknown"
#: The fields of a task the two copies must agree on, in the order they are reported.
FIELDS: Final = ("title", "text", "priority", "status", "labels", "dependencies")
#: The field named when a task is in only one of the two copies.
PRESENCE: Final = "presence"
#: The value a copy that lacks the task shows for :data:`PRESENCE`.
MISSING: Final = "missing"
#: The value a copy that has the task shows for :data:`PRESENCE`.
PRESENT: Final = "present"


@dataclass(frozen=True)
class Difference:
    """One field of one issue that is not the same in the store and on GitHub.

    ``number`` is the issue's number on GitHub; ``stored`` and ``tracker``
    are the field's value in each copy. A task in only one copy has the field
    :data:`PRESENCE`, with :data:`MISSING` on the side that lacks it.
    """

    number: int
    field: str
    stored: object
    tracker: object


def differences(
    store: BacklogStore, issues: Iterable[StoredIssue] | None
) -> list[Difference] | Literal["unknown"]:
    """Every difference between one look's open issues and the stored backlog.

    ``issues`` is ``None`` when the look could not read them, which gives
    :data:`UNKNOWN`. An empty list means the copies agree. A stored task
    without a GitHub number is not GitHub's work and is left out.
    """
    if issues is None:
        return UNKNOWN
    wanted = {issue.number: task_for(issue) for issue in issues}
    stored = _github_stored(store)
    found: list[Difference] = []
    for number in sorted(wanted.keys() | stored.keys()):
        found.extend(_compare(number, stored.get(number), wanted.get(number)))
    return found


def _github_stored(store: BacklogStore) -> dict[int, BacklogTask]:
    """The store's tasks that carry a GitHub number, keyed by that number."""
    kept: dict[int, BacklogTask] = {}
    for task in store.all_backlog_tasks():
        number = task.tracker_numbers.get(TRACKER)
        if number is not None:
            kept[number] = task
    return kept


def _compare(number: int, stored: BacklogTask | None, tracker: BacklogTask | None) -> list[Difference]:
    """The differences for one issue number, either a missing side or each unequal field.

    A stored task that is no longer open agrees with an issue that is not
    among the open ones; a closed stored task whose issue is open differs in
    its status.
    """
    if stored is None:
        return [Difference(number, PRESENCE, MISSING, PRESENT)]
    if tracker is None:
        return [Difference(number, PRESENCE, PRESENT, MISSING)] if stored.status == "open" else []
    return [
        Difference(number, name, getattr(stored, name), getattr(tracker, name))
        for name in FIELDS
        if _value(stored, name) != _value(tracker, name)
    ]


def _value(task: BacklogTask, name: str) -> object:
    """A field's value for comparing, with labels taken in no particular order."""
    value = getattr(task, name)
    return sorted(value) if name == "labels" else value


__all__ = ["FIELDS", "MISSING", "PRESENCE", "PRESENT", "UNKNOWN", "Difference", "differences"]
