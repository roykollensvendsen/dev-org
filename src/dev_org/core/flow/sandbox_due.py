"""Repeated snapshot-only changes file one lesson for the mount sandbox (issue #5062, DEL-R38).

DEL-R38 takes the mount sandbox (``bwrap`` or ``systemd-run --user``) as the
next step only once another leak is measured. The suite counts, day by day,
the changes in dev-org's folders that only the folder snapshot saw; the
``dev-org.snapshot-leaks.v1`` object of ``scripts/snapshot_leak_count.py``
carries them. :func:`decide` reads those days and answers what the board
needs: nothing while fewer than :data:`MIN_DAYS` of the last :data:`WINDOW`
days had such a change, a comment on the sandbox lesson already open, or one
new ``prio:2`` lesson naming the days, the paths and the suspect tests. The
caller hands the days and the open issues in and carries the decision out.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING

from dev_org.core.labels import READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

#: How many days back the watch looks, today included.
WINDOW = 7
#: How many of those days must have a snapshot-only change before a lesson.
MIN_DAYS = 3
#: The hidden line that marks the one sandbox lesson.
MARKER = "<!-- dev-org:sandbox-due -->"
#: The labels the lesson is filed with.
LABELS = ("prio:2", READY_LABEL, "type:delivery")
TITLE = "Lesson: snapshot-only changes keep coming back; decide the mount sandbox"

Day = tuple[str, list[tuple[str, list[str]]]]


def _paths(entry: Mapping[str, object]) -> list[tuple[str, list[str]]]:
    """Each snapshot-only change of one day as its path and its suspect tests."""
    raw = entry.get("paths")
    found: list[tuple[str, list[str]]] = []
    for item in raw if isinstance(raw, list) else []:
        suspects = item.get("suspects") if isinstance(item, dict) else None
        tests = [str(t) for t in suspects] if isinstance(suspects, list) else []
        found.append((str(item.get("path", "")) if isinstance(item, dict) else str(item), tests))
    return found


def _leak_days(days: Iterable[Mapping[str, object]], today: date) -> list[Day]:
    """The days inside the window that had at least one snapshot-only change, oldest first."""
    first = today - timedelta(days=WINDOW - 1)
    found: list[Day] = []
    for entry in days:
        day = date.fromisoformat(str(entry.get("day")))
        changes = _paths(entry)
        if first <= day <= today and changes:
            found.append((day.isoformat(), changes))
    return sorted(found)


def _evidence(leaks: Sequence[Day]) -> list[str]:
    """One heading per day, one line per path with its suspect tests."""
    lines: list[str] = []
    for day, changes in leaks:
        lines.append(f"- {day}: {len(changes)} snapshot-only changes")
        lines += [_change_line(path, tests) for path, tests in changes]
    return lines


def _change_line(path: str, tests: list[str]) -> str:
    """One changed path with the tests suspected of it."""
    return f"  - `{path}` (suspects: {', '.join(tests) or 'no suspect found'})"


def lesson_body(leaks: Sequence[Day]) -> str:
    """The new lesson's body: why, the days with their paths and suspects, and the decision asked for."""
    lines = [
        MARKER,
        "## Why",
        "",
        f"Changes only the folder snapshot saw came back on {len(leaks)} of the last {WINDOW} days.",
        "DEL-R38 names the mount sandbox (`bwrap` or `systemd-run --user`) as the next step",
        "once another leak is measured. The owner decides here whether to take that step.",
        "",
        "## Evidence",
        "",
        *_evidence(leaks),
        "",
        "## Acceptance criteria",
        "",
        "- [ ] 1. The owner decides on the mount sandbox step of DEL-R38, or each suspect test is fixed.",
        "",
        "## Depends on",
        "",
        "- nothing",
    ]
    return "\n".join(lines) + "\n"


def comment_body(leaks: Sequence[Day]) -> str:
    """The comment the open lesson gets with the days seen now."""
    days = ", ".join(day for day, _ in leaks)
    return "\n".join([f"Snapshot-only changes came back again, on {days}.", "", *_evidence(leaks)])


def open_lesson(issues: Iterable[Mapping[str, object]]) -> str | None:
    """The number of the open sandbox lesson, read from the issue bodies, or None."""
    for issue in issues:
        number = str(issue.get("number") or issue.get("external_id") or "")
        if MARKER in str(issue.get("body") or "") and number:
            return number.removeprefix("GH-")
    return None


def decide(
    days: Iterable[Mapping[str, object]], open_issues: Iterable[Mapping[str, object]], today: date
) -> dict[str, object] | None:
    """The lesson decision for the counted days, or ``None`` while too few days leaked."""
    leaks = _leak_days(days, today)
    if len(leaks) < MIN_DAYS:
        return None
    number = open_lesson(open_issues)
    if number is not None:
        return {"action": "comment", "issue": number, "body": comment_body(leaks)}
    return {"action": "file", "title": TITLE, "body": lesson_body(leaks), "labels": LABELS}


__all__ = ["LABELS", "MARKER", "MIN_DAYS", "WINDOW", "comment_body", "decide", "lesson_body", "open_lesson"]
