"""Decide the lesson an idle spell no relief rule explains needs (issue #3973, epic #3611).

The idle watch records ``flow.idle`` while lanes stand free and ready issues
wait on one blocker, and a relief that acts on that blocker records
``flow.relieved``. :func:`decide` reads one spell's records and answers what
should happen on the board, judging only: nothing for a spell no longer than
the limit or one a relief acted on; a comment on the lesson already open for
the same blocker; or one new lesson issue. The flow's ``IdleLesson`` and the
loop wiring's ``file_lesson`` carry a decision out with ``prio:1`` labels.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.flow.response import TITLE_MAX

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

#: How long a spell may last before its lesson is due.
GRACE = timedelta(minutes=15)

#: The hidden line that names the item an idle lesson is about.
_MARKER = "<!-- dev-org:idle-lesson item={item} -->"
_MARKER_RE = re.compile(r"<!-- dev-org:idle-lesson item=(.+?) -->")

#: Where a new relief rule goes, so the loop can take the lesson without a hand.
_FILES = ("src/dev_org/core/stall/idle_relief.py", "tests/test_idle_relief_record.py")

_CRITERIA = (
    "A relief rule acts on the item quoted in the evidence, or the reason it waits is removed.",
    "A replay test feeds the flow.idle records in the evidence and sees the spell relieved.",
)


def idle_marker(item: str) -> str:
    """The hidden line that ties a lesson issue's body to the item it is about."""
    return _MARKER.format(item=item)


def open_idle_lessons(issues: Iterable[Mapping[str, object]]) -> dict[str, str]:
    """Blocking item -> open idle lesson issue number, read from the issue bodies."""
    found: dict[str, str] = {}
    for issue in issues:
        match = _MARKER_RE.search(str(issue.get("body") or ""))
        number = str(issue.get("number") or issue.get("external_id") or issue.get("id") or "")
        if match and number:
            found.setdefault(match.group(1), number.removeprefix("GH-"))
    return found


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


def _at(record: Mapping[str, object]) -> datetime:
    return datetime.fromisoformat(str(record.get("occurred_at")))


def _kind(record: Mapping[str, object]) -> str:
    return str(record.get("event_type") or "")


def _relieved(records: Iterable[Mapping[str, object]], blocker: str) -> bool:
    """Whether a ``flow.relieved`` among the records acted on this blocker."""
    for record in records:
        if _kind(record) != "flow.relieved":
            continue
        payload = _payload(record)
        spell = payload.get("spell")
        named = spell.get("blocker") if isinstance(spell, dict) else None
        if blocker in {str(named), str(payload.get("blocker"))}:
            return True
    return False


def _start(idle: Sequence[Mapping[str, object]]) -> datetime:
    """When the spell began: the first record's time less the idle time it reports."""
    idle_s = _payload(idle[0]).get("idle_s")
    return _at(idle[0]) - timedelta(seconds=float(idle_s) if isinstance(idle_s, int | float) else 0.0)


def _evidence(idle: Sequence[Mapping[str, object]]) -> list[str]:
    """The spell's start, free lanes, waiting issues and its ``flow.idle`` records."""
    last = _payload(idle[-1])
    waiting = last.get("waiting")
    names = ", ".join(str(w) for w in waiting) if isinstance(waiting, list) else ""
    excerpt = [json.dumps(dict(record), sort_keys=True, default=str) for record in idle]
    return [
        f"- Spell started: {_start(idle).isoformat()}",
        f"- Free lanes: {last.get('free_lanes')}",
        f"- Waiting issues: {names or 'none named'}",
        "",
        "The spell's `flow.idle` records:",
        "",
        "```json",
        *excerpt,
        "```",
    ]


def lesson_body(blocker: str, idle: Sequence[Mapping[str, object]]) -> str:
    """A new lesson's body: why, the trace excerpt, a replay test asked for, and its files."""
    lines = [
        idle_marker(blocker),
        "## Why",
        "",
        f"Lanes stood free while ready issues waited on {blocker}, past the idle watch's limit,",
        "and no relief rule acted on it. The next variant of this stall should be relieved by a rule.",
        "",
        "## Evidence",
        "",
        *_evidence(idle),
        "",
        "## Acceptance criteria",
        "",
        *(f"- [ ] {n}. {text}" for n, text in enumerate(_CRITERIA, start=1)),
        "",
        "## Depends on",
        "",
        "- nothing",
        "",
        "## Expected files",
        "",
        *(f"- {path}" for path in _FILES),
    ]
    return "\n".join(lines) + "\n"


def comment_body(blocker: str, idle: Sequence[Mapping[str, object]]) -> str:
    """The comment an open lesson gets when another spell waits on the same blocker."""
    return "\n".join(
        [f"Lanes stood idle on {blocker} again, and no relief rule acted.", "", *_evidence(idle)]
    )


def lesson_title(blocker: str) -> str:
    """The lesson's title, never over the board's title limit."""
    title = f"Lesson: lanes idle on {blocker}, no rule explains"
    return title if len(title) <= TITLE_MAX else "Lesson: lanes idle, no relief rule explains"


def decide(
    records: Sequence[Mapping[str, object]],
    open_issues: Iterable[Mapping[str, object]],
    limit: timedelta = GRACE,
    until: datetime | None = None,
) -> dict[str, object] | None:
    """The lesson decision for one spell's trace records, or ``None`` when none is due.

    The spell lasts from its start to ``until``, or to its last record when no end is given.
    """
    idle = [record for record in records if _kind(record) == "flow.idle"]
    blocker = str(_payload(idle[-1]).get("blocker") or "") if idle else ""
    if not blocker or _relieved(records, blocker):
        return None
    if (until or _at(idle[-1])) - _start(idle) < limit:
        return None
    number = open_idle_lessons(open_issues).get(blocker)
    if number is not None:
        return {"action": "comment", "issue": number, "body": comment_body(blocker, idle), "subject": blocker}
    return {
        "action": "file",
        "title": lesson_title(blocker),
        "body": lesson_body(blocker, idle),
        "subject": blocker,
    }


__all__ = [
    "GRACE",
    "comment_body",
    "decide",
    "idle_marker",
    "lesson_body",
    "lesson_title",
    "open_idle_lessons",
]
