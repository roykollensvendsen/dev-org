"""An idle spell that no relief rule explains files one lesson issue (issue #3637, epic #3611).

The idle watch (issue #3613) records ``flow.idle`` once lanes have stood free
past its limit while ready issues wait on one item, and a relief that acts on
that item records ``flow.relieved`` (issue #3622). :class:`IdleLesson` reads
those events as the loop sends them. When a named spell ends, or outlasts a
second limit, with no relief, it files one ``prio:1`` lesson issue with the
spell's start, its free lanes, its waiting issues and the ``flow.idle``
records it saw. When a lesson for the same item is already open, it comments
there instead. A spell is acted on once, however many passes see it.

It files through the board contract of ``response.py``; the caller chooses
the adapter (ADR-DEV-012).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING

from dev_org.core.flow.response import LESSON_LABELS, TITLE_MAX

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from datetime import datetime

    from dev_org.core.flow.response import LessonBoard

#: How long a named spell may wait for a relief before its lesson is filed.
GRACE = timedelta(minutes=15)

#: The hidden line that names the item an idle lesson is about.
_MARKER = "<!-- dev-org:idle-lesson item={item} -->"
_MARKER_RE = re.compile(r"<!-- dev-org:idle-lesson item=(.+?) -->")

#: Where a new relief rule goes, so the loop can take the lesson without a hand.
_FILES = ("src/dev_org/core/stall/idle_relief.py", "tests/test_idle_relief_record.py")

_CRITERIA = (
    "A relief rule acts on the item quoted in the evidence, or the reason it waits is removed.",
    "A test replays the flow.idle records in the evidence and sees the spell relieved.",
)


@dataclass
class _Spell:
    """One named spell the lesson waits on: its ``flow.idle`` records and when it was named."""

    item: str
    named_at: datetime
    start: datetime
    records: list[dict[str, object]] = field(default_factory=list)


def open_idle_lessons(issues: Iterable[Mapping[str, object]]) -> dict[str, str]:
    """Blocking item -> open idle lesson issue number, read from the issue bodies."""
    found: dict[str, str] = {}
    for issue in issues:
        match = _MARKER_RE.search(str(issue.get("body") or ""))
        number = str(issue.get("number") or issue.get("external_id") or issue.get("id") or "")
        if match and number:
            found.setdefault(match.group(1), number.removeprefix("GH-"))
    return found


def _title(item: str) -> str:
    title = f"Lesson: lanes idle on {item}, no rule explains"
    return title if len(title) <= TITLE_MAX else "Lesson: lanes idle, no relief rule explains"


def _excerpt(spell: _Spell) -> str:
    return "\n".join(json.dumps(record, sort_keys=True, default=str) for record in spell.records)


def _facts(spell: _Spell) -> list[str]:
    """The spell's start, free lanes and waiting issues, as lines of a body."""
    last = spell.records[-1]["payload"]
    payload = last if isinstance(last, dict) else {}
    waiting = payload.get("waiting")
    names = ", ".join(str(w) for w in waiting) if isinstance(waiting, list) else ""
    return [
        f"- Spell started: {spell.start.isoformat()}",
        f"- Free lanes: {payload.get('free_lanes')}",
        f"- Waiting issues: {names or 'none named'}",
    ]


def _evidence(spell: _Spell) -> list[str]:
    return [*_facts(spell), "", "The spell's `flow.idle` records:", "", "```json", _excerpt(spell), "```"]


def lesson_body(spell: _Spell) -> str:
    """The lesson issue's body: why, evidence, criteria, dependencies and files."""
    lines = [
        _MARKER.format(item=spell.item),
        "## Why",
        "",
        f"Lanes stood free while ready issues waited on {spell.item}, past the idle watch's limit,",
        "and no relief rule acted on it. The next variant of this stall should be relieved by a rule.",
        "",
        "## Evidence",
        "",
        *_evidence(spell),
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


def comment_body(spell: _Spell) -> str:
    """The comment an open lesson gets when another spell waits on the same item."""
    return "\n".join(
        [f"Lanes stood idle on {spell.item} again, and no relief rule acted.", "", *_evidence(spell)]
    )


def _relieved_items(payload: Mapping[str, object]) -> set[str]:
    """The items a ``flow.relieved`` acted on: its spell's blocker, or the blocker it passed over."""
    spell = payload.get("spell")
    named = spell.get("blocker") if isinstance(spell, dict) else None
    return {str(item) for item in (named, payload.get("blocker")) if item}


def _at(payload: Mapping[str, object], at: datetime) -> dict[str, object]:
    return {"event_type": "flow.idle", "occurred_at": at.isoformat(), "payload": dict(payload)}


class IdleLesson:
    """Turn each idle spell that no relief explains into one lesson issue or one comment."""

    def __init__(self, *, board: LessonBoard, grace: timedelta = GRACE) -> None:
        """Bind the lesson to the board it files through."""
        self._board = board
        self._grace = grace
        self._spell: _Spell | None = None
        self.acted: dict[str, str] = {}

    def on_event(self, kind: str, payload: Mapping[str, object], at: datetime) -> str | None:
        """Read one loop event at ``at``; return the issue filed or commented on, if any."""
        if kind == "flow.idle":
            self._named(payload, at)
            return None
        if self._spell is None:
            return None
        if kind == "flow.relieved":
            if self._spell.item in _relieved_items(payload):
                self._spell = None
            return None
        if kind == "flow.idle_ended" or at - self._spell.named_at >= self._grace:
            spell, self._spell = self._spell, None
            return self._act(spell)
        return None

    def _named(self, payload: Mapping[str, object], at: datetime) -> None:
        item = str(payload.get("blocker") or "")
        if not item:
            return
        if self._spell is not None and self._spell.item == item:
            self._spell.records.append(_at(payload, at))
            return
        idle_s = payload.get("idle_s")
        start = at - timedelta(seconds=float(idle_s) if isinstance(idle_s, int | float) else 0.0)
        self._spell = _Spell(item, at, start, [_at(payload, at)])

    def _act(self, spell: _Spell) -> str:
        key = f"{spell.item}@{spell.start.isoformat()}"
        if key in self.acted:
            return self.acted[key]
        number = open_idle_lessons(self._board.fetch_changes()).get(spell.item)
        if number is not None:
            self._board.add_issue_comment(number, comment_body(spell))
        else:
            number = self._board.create_issue(
                title=_title(spell.item), body=lesson_body(spell), labels=LESSON_LABELS, milestone=None
            )
        self.acted[key] = number
        return number


__all__ = ["GRACE", "IdleLesson", "comment_body", "lesson_body", "open_idle_lessons"]
