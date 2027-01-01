"""Raise one lesson a day for each rule that met its situations and never acted (issue #4446).

:class:`SilentRuleWatch` runs ``rule_check.check`` once per ``every`` over
the trace. For each silent rule it writes one :data:`SILENT` record holding a
lesson's title and body, which name the rule, each situation with its time
and pull request, and the event the rule should have written. A rule is
raised once per day: an earlier :data:`SILENT` record of the same rule and
day, in the trace or in this watch's memory, keeps it quiet. Filing the
issue is the caller's job (ADR-DEV-012), as for the stopped-issue lesson.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.response import TITLE_MAX
from dev_org.core.observe.flow.flow.rule_check import EVENTS as CHECK_EVENTS
from dev_org.core.observe.flow.flow.rule_check import RuleReport, check

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

#: What a silent rule records, with the lesson's title and body.
SILENT = "flow.rule_silent"

#: Every trace kind the watch reads.
EVENTS = (*CHECK_EVENTS, SILENT)

#: How often the trace is checked.
EVERY = timedelta(hours=1)


def lesson_title(found: RuleReport) -> str:
    """The lesson's title, never over the board's title limit."""
    return f"Lesson: rule {found.rule} never acted"[:TITLE_MAX]


def lesson_body(found: RuleReport) -> str:
    """The lesson's body: the rule, its situations with times and PRs, and the event it expected."""
    lines = [
        "## Why",
        "",
        f"The rule `{found.rule}` met {len(found.situations)} situations it is meant for in the last",
        f"24 hours and acted on none: the trace holds no `{found.expected}`. A broken rule must not",
        "look like a quiet day (specification 8.5).",
        "",
        "## Evidence",
        "",
        *(f"- {s.at or 'unknown time'}: PR #{s.pr}" for s in found.situations),
        "",
        "## Acceptance criteria",
        "",
        f"- [ ] 1. The rule `{found.rule}` writes `{found.expected}` for the situations above.",
        "- [ ] 2. A replay test feeds these situations and sees the rule act.",
        "",
        "## Depends on",
        "",
        "- nothing",
    ]
    return "\n".join(lines) + "\n"


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


def raised_today(records: Sequence[Mapping[str, object]], day: str) -> set[str]:
    """The rules a :data:`SILENT` record already raised on ``day``."""
    silent = (_payload(r) for r in records if r.get("event_type") == SILENT)
    return {str(p.get("rule")) for p in silent if p.get("day") == day}


class SilentRuleWatch:
    """Once per ``every``: one lesson record per silent rule, once per rule per day."""

    def __init__(
        self,
        read: Callable[[], list[dict[str, object]]],
        emit: Callable[[str, dict[str, object]], None],
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        every: timedelta = EVERY,
    ) -> None:
        """Bind the watch to the trace, the event sink, the clock and its pace."""
        self._read = read
        self._emit = emit
        self._now = now
        self._every = every
        self._due = now()
        self._raised: set[tuple[str, str]] = set()

    def step(self) -> list[str]:
        """Check when due, and return the rules raised this pass."""
        now = self._now()
        if now < self._due:
            return []
        self._due = now + self._every
        records = self._read()
        day = now.astimezone(UTC).date().isoformat()
        done = raised_today(records, day) | {rule for rule, on in self._raised if on == day}
        due = [found for found in check(records, now) if found.silent and found.rule not in done]
        for found in due:
            self._raised.add((found.rule, day))
            self._emit(SILENT, _record(found, day))
        return [found.rule for found in due]


def _record(found: RuleReport, day: str) -> dict[str, object]:
    situations = [{"at": s.at, "pr": s.pr} for s in found.situations]
    return {
        "rule": found.rule,
        "day": day,
        "expected": found.expected,
        "situations": situations,
        "title": lesson_title(found),
        "body": lesson_body(found),
    }


__all__ = ["EVENTS", "EVERY", "SILENT", "SilentRuleWatch", "lesson_body", "lesson_title", "raised_today"]
