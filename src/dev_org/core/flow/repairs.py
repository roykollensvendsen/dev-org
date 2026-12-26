"""Say, for each merged change, whether a later one had to repair it (issue #4480).

The merge rate counts what went in, not what held. :func:`judge` reads merged
pull requests in time order and links each to the first later one, within 7
days, that repaired it: a ``revert`` or a ``fix`` that names it or its issue.
A ``fix`` that only removes lines the change wrote is kept apart as "maybe",
because lines are also rewritten for other reasons. The functions are pure:
the caller reads GitHub and Git.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: How long after a merge a repair still counts as a repair of it.
REPAIR_WINDOW = timedelta(days=7)

REPAIRED = "repaired"
MAYBE = "maybe"
TOO_NEW = "too_new"
HELD = "held"

#: A shorter line, such as a bracket or ``return``, says nothing about who wrote it.
SHORTEST_LINE = 12

_KIND = re.compile(r"(fix|revert)\b", re.IGNORECASE)
_NUMBER = re.compile(r"#(\d+)\b")
_COMMIT = re.compile(r"\b[0-9a-f]{7,40}\b")

#: A file's path and the text of one line in it.
Line = tuple[str, str]


@dataclass(frozen=True)
class Change:
    """One merged pull request: what it says, the issues it delivers, and the lines it wrote and removed."""

    number: int
    title: str
    merged_at: datetime
    says: str = ""
    issues: frozenset[int] = frozenset()
    commits: tuple[str, ...] = ()
    added: frozenset[Line] = frozenset()
    removed: frozenset[Line] = frozenset()


@dataclass(frozen=True)
class Verdict:
    """How one change has held so far, and the pull request that repaired it, if any."""

    change: Change
    state: str
    by: int | None = None


def _kind(change: Change) -> str:
    """``fix`` or ``revert`` when the title says so, else nothing."""
    found = _KIND.match(change.title)
    return found[1].lower() if found else ""


@dataclass(frozen=True)
class _Repair:
    """A fix or revert with the numbers it names and, for a revert, the commits it names."""

    change: Change
    numbers: frozenset[int]
    commits: tuple[str, ...]

    def repairs(self, change: Change) -> bool:
        """Whether it names ``change``'s pull request, an issue it delivers, or a commit it reverts."""
        if change.number in self.numbers or not self.numbers.isdisjoint(change.issues):
            return True
        return bool(self.commits) and any(commit.startswith(self.commits) for commit in change.commits)


def _repair(change: Change) -> _Repair:
    """Read once what a fix or revert names."""
    numbers = {int(number) for number in _NUMBER.findall(f"{change.title}\n{change.says}")}
    commits = _COMMIT.findall(change.says) if _kind(change) == "revert" else []
    return _Repair(change, change.issues | numbers, tuple(commits))


def _in_time(change: Change, later: Change) -> bool:
    return change.merged_at < later.merged_at <= change.merged_at + REPAIR_WINDOW


def _telling(lines: Iterable[Line]) -> list[Line]:
    return [line for line in lines if len(line[1].strip()) >= SHORTEST_LINE]


def _rewritten(ordered: list[Change]) -> dict[int, int]:
    """Each change whose lines a later fix removed in time, with the first such fix.

    A line belongs to the last change that wrote it.
    """
    writer: dict[Line, Change] = {}
    found: dict[int, int] = {}
    for change in ordered:
        if _kind(change) == "fix":
            writers = (writer[line] for line in _telling(change.removed) if line in writer)
            for wrote in writers:
                if _in_time(wrote, change):
                    found.setdefault(wrote.number, change.number)
        writer.update(dict.fromkeys(_telling(change.added), change))
    return found


def judge(changes: Iterable[Change], now: datetime) -> list[Verdict]:
    """Each merged change, oldest first, with how it has held up to ``now``.

    ``repaired`` and ``maybe`` name the first later change that repaired it.
    Without one, a change merged less than 7 days ago is ``too_new`` to tell.
    """
    ordered = sorted(changes, key=lambda change: (change.merged_at, change.number))
    repairs = [_repair(change) for change in ordered if _kind(change)]
    rewritten = _rewritten(ordered)

    def verdict(change: Change) -> Verdict:
        for repair in repairs:
            if _in_time(change, repair.change) and repair.repairs(change):
                return Verdict(change, REPAIRED, repair.change.number)
        if change.number in rewritten:
            return Verdict(change, MAYBE, rewritten[change.number])
        return Verdict(change, TOO_NEW if _open(change, now) else HELD)

    return [verdict(change) for change in ordered]


def _open(change: Change, now: datetime) -> bool:
    """Whether a repair of ``change`` can still come in time."""
    return now < change.merged_at + REPAIR_WINDOW


def _day_row(day: str, verdicts: list[Verdict], now: datetime) -> dict[str, object]:
    states = Counter(verdict.state for verdict in verdicts)
    still_open = any(_open(verdict.change, now) for verdict in verdicts)

    def count(state: str) -> int | None:
        """The day's count; nothing, never 0, while a repair can still come."""
        return None if still_open and not states[state] else states[state]

    return {
        "day": day,
        "merged": len(verdicts),
        "repaired": count(REPAIRED),
        "maybe_repaired": count(MAYBE),
        "too_new": states[TOO_NEW],
    }


def per_day(verdicts: Iterable[Verdict], now: datetime) -> list[Mapping[str, object]]:
    """For each day (UTC) with a merge: the merged changes and how many were repaired, maybe, or too new."""
    days: dict[str, list[Verdict]] = {}
    for verdict in verdicts:
        day = verdict.change.merged_at.astimezone(UTC).date().isoformat()
        days.setdefault(day, []).append(verdict)
    return [_day_row(day, days[day], now) for day in sorted(days)]


__all__ = [
    "HELD",
    "MAYBE",
    "REPAIRED",
    "REPAIR_WINDOW",
    "TOO_NEW",
    "Change",
    "Verdict",
    "judge",
    "per_day",
]
