"""File one lesson when snapshot-only changes come back on several days (DEL-R38, issue #5062).

DEL-R38 takes the mount sandbox step (``bwrap`` or ``systemd-run --user``)
only once another leak is measured. ``scripts/snapshot_leak_count.py`` counts,
per day, the changes in dev-org's folders that only the folder snapshot saw,
as one ``dev-org.snapshot-leaks.v1`` document. :class:`SandboxDueWatch` reads
that document, keeps each day with changes in the trace as :data:`LEAKS`, so
the days outlive the test folders they were read from, and :func:`decide`
turns the last seven days into one decision: nothing below three such days, a
new lesson issue, or a comment with the new days on the lesson already open.
Filing it is the caller's job (ADR-DEV-012).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.flow.response import TITLE_MAX

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from dev_org.core.board import BoardIssue

#: One day with snapshot-only changes, kept in the trace with its paths.
LEAKS = "flow.snapshot_leaks"
#: A decision to file or comment on the sandbox lesson, with the days it names.
SANDBOX_DUE = "flow.sandbox_due"
#: The trace kinds the watch reads.
EVENTS = (LEAKS, SANDBOX_DUE)
#: How many days with changes, within the window, make the lesson due.
DAYS_NEEDED = 3
#: How many days back, today included, the watch looks.
WINDOW_DAYS = 7
#: How often the watch reads the counts.
EVERY = timedelta(hours=1)
#: The hidden line that marks the sandbox lesson's body.
MARKER = "<!-- dev-org:sandbox-due -->"

_MARKER_RE = re.compile(re.escape(MARKER))

Change = tuple[str, tuple[str, ...]]


@dataclass(frozen=True)
class LeakDay:
    """One day with snapshot-only changes: each changed path and the tests it suspects."""

    day: str
    changes: tuple[Change, ...]

    def as_payload(self) -> dict[str, object]:
        """The day as a trace record's payload."""
        return {"day": self.day, "paths": [{"path": p, "suspects": list(s)} for p, s in self.changes]}


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


def _change(entry: object) -> Change | None:
    if not isinstance(entry, dict):
        return None
    suspects = entry.get("suspects")
    tests = tuple(str(t) for t in suspects) if isinstance(suspects, list) else ()
    return str(entry.get("path") or ""), tests


def _leak_day(entry: Mapping[str, object]) -> LeakDay | None:
    """One day of a count or a trace record, or None when it holds no change."""
    paths = entry.get("paths")
    found = [_change(p) for p in paths] if isinstance(paths, list) else []
    changes = tuple(c for c in found if c is not None)
    return LeakDay(str(entry.get("day") or ""), changes) if changes else None


def counted_days(document: Mapping[str, object] | None) -> list[LeakDay]:
    """The days with snapshot-only changes in one ``dev-org.snapshot-leaks.v1`` document.

    A day counted in several folders is one day holding all of their changes.
    """
    days = document.get("days") if document else None
    found = [_leak_day(d) for d in days if isinstance(d, dict)] if isinstance(days, list) else []
    merged: dict[str, LeakDay] = {}
    for day in (d for d in found if d is not None):
        earlier = merged.get(day.day)
        merged[day.day] = day if earlier is None else LeakDay(day.day, earlier.changes + day.changes)
    return list(merged.values())


def recorded_days(records: Sequence[Mapping[str, object]]) -> dict[str, LeakDay]:
    """The days the trace already keeps, by day."""
    found = (_leak_day(_payload(r)) for r in records if r.get("event_type") == LEAKS)
    return {d.day: d for d in found if d is not None}


def reported_days(records: Sequence[Mapping[str, object]]) -> set[str]:
    """The days an earlier lesson or comment already named."""
    named: set[str] = set()
    for record in records:
        days = _payload(record).get("days") if record.get("event_type") == SANDBOX_DUE else None
        named |= {str(d) for d in days} if isinstance(days, list) else set()
    return named


def in_window(days: Iterable[LeakDay], today: date) -> list[LeakDay]:
    """The days within the last :data:`WINDOW_DAYS` days, today included, oldest first."""
    first = (today - timedelta(days=WINDOW_DAYS - 1)).isoformat()
    return sorted((d for d in days if first <= d.day <= today.isoformat()), key=lambda d: d.day)


def open_lesson(issues: Iterable[BoardIssue]) -> str | None:
    """The number of the open sandbox lesson, read from its marker, or None."""
    found = (i.external_id for i in issues if _MARKER_RE.search(i.body))
    number = next(found, None)
    return None if number is None else number.removeprefix("GH-").removeprefix("#")


def _evidence(days: Sequence[LeakDay]) -> list[str]:
    lines: list[str] = []
    for day in days:
        lines.append(f"- {day.day}: {len(day.changes)} snapshot-only changes")
        lines += [
            f"  - `{path}` (suspects: {', '.join(tests) or 'none found'})" for path, tests in day.changes
        ]
    return lines


def lesson_title(days: Sequence[LeakDay]) -> str:
    """The lesson's title, never over the board's title limit."""
    return f"Lesson: snapshot-only leaks on {len(days)} of the last {WINDOW_DAYS} days"[:TITLE_MAX]


def lesson_body(days: Sequence[LeakDay]) -> str:
    """The lesson's body: why, the days with their paths and suspects, and the sandbox step to decide."""
    lines = [
        MARKER,
        "## Why",
        "",
        f"Changes in dev-org's folders that only the folder snapshot saw came back on {len(days)}",
        f"of the last {WINDOW_DAYS} days. DEL-R38 takes the mount sandbox step (`bwrap` or",
        "`systemd-run --user`) once another leak is measured; this is that measure, and the",
        "owner decides about the sandbox from here.",
        "",
        "## Evidence",
        "",
        *_evidence(days),
        "",
        "## Acceptance criteria",
        "",
        "- [ ] 1. The owner decides whether to take the mount sandbox step of DEL-R38.",
        "- [ ] 2. Each suspect test above writes nothing in the operator's folders, or the sandbox stops it.",
        "",
        "## Depends on",
        "",
        "- nothing",
    ]
    return "\n".join(lines) + "\n"


def comment_body(days: Sequence[LeakDay]) -> str:
    """The comment that adds new days to the open lesson."""
    head = f"Snapshot-only changes came back on {len(days)} more days (DEL-R38, mount sandbox step):"
    return "\n".join([head, "", *_evidence(days)]) + "\n"


def decide(
    days: Iterable[LeakDay], reported: set[str], open_issue: str | None, today: date
) -> dict[str, object] | None:
    """The lesson decision: None below :data:`DAYS_NEEDED` days or with no new day, else file or comment."""
    recent = in_window(days, today)
    fresh = [d for d in recent if d.day not in reported]
    if len(recent) < DAYS_NEEDED or not fresh:
        return None
    if open_issue is not None:
        named = [d.day for d in fresh]
        return {"action": "comment", "issue": open_issue, "body": comment_body(fresh), "days": named}
    named = [d.day for d in recent]
    return {"action": "file", "title": lesson_title(recent), "body": lesson_body(recent), "days": named}


class SandboxDueWatch:
    """Once per ``every``: keep the new days with changes, then file or comment on the sandbox lesson."""

    def __init__(
        self,
        counts: Callable[[], Mapping[str, object] | None],
        read: Callable[[], list[dict[str, object]]],
        issues: Callable[[], Sequence[BoardIssue]],
        emit: Callable[[str, dict[str, object]], None],
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Bind the watch to the counts, the trace, the board's open issues, the event sink and the clock."""
        self._counts = counts
        self._read = read
        self._issues = issues
        self._emit = emit
        self._now = now
        self._due = now()

    def step(self) -> dict[str, object] | None:
        """Read the counts when due; answer the decision written, or None."""
        now = self._now()
        if now < self._due:
            return None
        self._due = now + EVERY
        records = self._read()
        kept = recorded_days(records)
        for day in counted_days(self._counts()):
            if day.day not in kept:
                kept[day.day] = day
                self._emit(LEAKS, day.as_payload())
        today, reported = now.astimezone(UTC).date(), reported_days(records)
        # The board is read only once a lesson is due, so a quiet week costs no board read.
        if decide(kept.values(), reported, None, today) is None:
            return None
        decision = decide(kept.values(), reported, open_lesson(self._issues()), today)
        if decision is not None:
            self._emit(SANDBOX_DUE, {**decision, "subject": "sandbox"})
        return decision


__all__ = [
    "DAYS_NEEDED",
    "EVENTS",
    "LEAKS",
    "MARKER",
    "SANDBOX_DUE",
    "WINDOW_DAYS",
    "LeakDay",
    "SandboxDueWatch",
    "comment_body",
    "counted_days",
    "decide",
    "in_window",
    "lesson_body",
    "lesson_title",
    "open_lesson",
    "recorded_days",
    "reported_days",
]
