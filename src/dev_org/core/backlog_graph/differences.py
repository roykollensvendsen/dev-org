"""Where dev-org's stored tasks and the tasks read from the tracker differ.

The loop may read the stored tasks only once they have matched the tracker
for some days (docs/design/own-backlog.md, steps 2 and 3). This module
compares two lists of tasks and reads neither the store nor the tracker, so
the caller brings both. Tasks are paired by ID, which occurs once in a list.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.state.models import BacklogTask

__all__ = ["BacklogDifferences", "FieldDifference", "compare"]

#: The fields whose order says nothing: the same entries in any order are equal.
_UNORDERED_FIELDS = frozenset({"labels", "dependencies"})


@dataclass(frozen=True)
class FieldDifference:
    """One field of one task that says different things on the two sides."""

    task_id: str
    field: str
    stored: object
    tracker: object


@dataclass(frozen=True)
class BacklogDifferences:
    """Every difference between the two sides, ordered by task ID."""

    missing_in_store: tuple[str, ...]
    missing_in_tracker: tuple[str, ...]
    fields: tuple[FieldDifference, ...]


def compare(stored: Iterable[BacklogTask], tracker: Iterable[BacklogTask]) -> BacklogDifferences:
    """Name each task missing on either side, and each field that differs with both values."""
    in_store = {task.id: task for task in stored}
    in_tracker = {task.id: task for task in tracker}
    return BacklogDifferences(
        missing_in_store=tuple(sorted(in_tracker.keys() - in_store.keys())),
        missing_in_tracker=tuple(sorted(in_store.keys() - in_tracker.keys())),
        fields=tuple(
            difference
            for task_id in sorted(in_store.keys() & in_tracker.keys())
            for difference in _field_differences(in_store[task_id], in_tracker[task_id])
        ),
    )


def _field_differences(stored: BacklogTask, tracker: BacklogTask) -> list[FieldDifference]:
    theirs = tracker.model_dump(mode="json")
    return [
        FieldDifference(stored.id, name, ours, theirs[name])
        for name, ours in stored.model_dump(mode="json").items()
        if _comparable(name, ours) != _comparable(name, theirs[name])
    ]


def _comparable(name: str, value: object) -> object:
    return sorted(value) if name in _UNORDERED_FIELDS and isinstance(value, list) else value
