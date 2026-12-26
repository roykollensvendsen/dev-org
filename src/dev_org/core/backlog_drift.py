"""Compare dev-org's stored tasks with the tasks read from GitHub (own-backlog.md, step 2).

The database keeps whole tasks, filled from GitHub at each look, and GitHub
still decides (docs/design/own-backlog.md, step 2). Until step 3 can start,
someone must be able to tell when the two agree. This module is the pure
comparison: given the stored tasks and the tasks read from GitHub, both as
comparable views keyed by GitHub number, it names each task found on only one
side and each field that differs on a task both sides hold.

A task the store keeps as history (delivered or closed) is not reported as
missing from the open issues: it is done, so the open read has no reason to
carry it. The mapping from the store's and GitHub's own shapes into these
views is the caller's (the command), so this module knows neither.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The schema of the JSON report ``dev-org backlog differences --json`` prints.
FORMAT = "dev-org.backlog-drift.v1"

#: The statuses of a task the store keeps as history: it is done, so the open
#: GitHub read has no reason to carry it and it is never reported as missing.
HISTORY_STATUSES = frozenset({"delivered", "closed"})

#: The fields compared on a task both sides hold, in report order.
COMPARED_FIELDS = ("title", "status", "labels", "text")


@dataclass(frozen=True)
class ComparableTask:
    """One task as both sides see it, keyed by its GitHub number."""

    number: int
    title: str = ""
    status: str = ""
    labels: tuple[str, ...] = ()
    text: str = ""


@dataclass(frozen=True)
class DriftReport:
    """What the stored tasks and GitHub disagree on."""

    #: The numbers held by the store but not by the open GitHub read, excluding
    #: the tasks the store keeps as history.
    only_stored: tuple[int, ...] = ()
    #: The numbers the open GitHub read holds but the store does not.
    only_github: tuple[int, ...] = ()
    #: For each number on both sides, the fields whose values differ.
    differing: dict[int, tuple[str, ...]] = field(default_factory=dict)

    def has_differences(self) -> bool:
        """Whether the two sides differ at all."""
        return bool(self.only_stored or self.only_github or self.differing)


def compare(stored: Iterable[ComparableTask], github: Iterable[ComparableTask]) -> DriftReport:
    """The drift between the stored tasks and the tasks read from GitHub.

    A stored task whose status is history is never named as missing: it is
    done, so the open read has no reason to carry it.
    """
    stored_by = _by_number(stored)
    github_by = _by_number(github)
    return DriftReport(
        only_stored=_only_stored(stored_by, github_by),
        only_github=_only_github(stored_by, github_by),
        differing=_differing(stored_by, github_by),
    )


def _by_number(tasks: Iterable[ComparableTask]) -> dict[int, ComparableTask]:
    """The tasks by GitHub number; a duplicate number keeps the last."""
    return {task.number: task for task in tasks}


def _only_stored(
    stored_by: dict[int, ComparableTask], github_by: dict[int, ComparableTask]
) -> tuple[int, ...]:
    """The stored numbers the open GitHub read lacks, history left out."""
    return tuple(
        sorted(
            number
            for number, task in stored_by.items()
            if number not in github_by and task.status not in HISTORY_STATUSES
        )
    )


def _only_github(
    stored_by: dict[int, ComparableTask], github_by: dict[int, ComparableTask]
) -> tuple[int, ...]:
    """The GitHub numbers the store lacks."""
    return tuple(sorted(number for number in github_by if number not in stored_by))


def _differing(
    stored_by: dict[int, ComparableTask], github_by: dict[int, ComparableTask]
) -> dict[int, tuple[str, ...]]:
    """For each number on both sides, the fields whose values differ."""
    differing: dict[int, tuple[str, ...]] = {}
    for number in sorted(stored_by.keys() & github_by.keys()):
        fields = _fields(stored_by[number], github_by[number])
        if fields:
            differing[number] = fields
    return differing


def _fields(stored: ComparableTask, github: ComparableTask) -> tuple[str, ...]:
    """The compared fields whose values differ between the two sides."""
    return tuple(
        name for name in COMPARED_FIELDS if getattr(stored, name) != getattr(github, name)
    )


__all__ = [
    "COMPARED_FIELDS",
    "FORMAT",
    "HISTORY_STATUSES",
    "ComparableTask",
    "DriftReport",
    "compare",
]
