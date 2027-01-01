"""Check, one watch round later, whether a relief lifted its idle spell (issue #4072, epic #3611).

A relief records ``flow.relieved`` naming the blocker it acted on. When the
next round of the watch still finds lanes free and the same item as the
spell's top blocker, the relief did not help: :class:`ReliefEffect` answers
one ``flow.relief_ineffective`` with the rule, the blocker and both rounds'
times and records, and refuses that rule on that blocker for the rest of the
spell. A pick, the end of the spell, or another top blocker lifts it, and then
nothing is recorded. It only reads the events the loop already sends.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.response import LESSON_LABELS, TITLE_MAX
from dev_org.core.observe.flow.flow.unexplained import LESSON_LABEL

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from dev_org.core.observe.flow.flow.response import LessonBoard

#: The record of a relief the next round found had not lifted its blocker.
INEFFECTIVE = "flow.relief_ineffective"

#: The events that show the lanes took work or the spell is over.
_LIFTED = frozenset({"loop.picked", "flow.idle_ended"})


def _bare(item: object) -> str:
    """An item without ``PR ``, ``#`` or ``GH-``, so ``#863`` and ``GH-863`` match."""
    return str(item or "").removeprefix("PR ").removeprefix("#").removeprefix("GH-")


def relieved_blocker(payload: Mapping[str, object]) -> str:
    """The bare blocker a ``flow.relieved`` acted on: its item, its blocker, or its spell's."""
    spell = payload.get("spell")
    named = spell.get("blocker") if isinstance(spell, dict) else None
    for item in (payload.get("item"), payload.get("blocker"), named):
        if item:
            return _bare(item)
    return ""


def idle_top(payload: Mapping[str, object]) -> str:
    """The bare top blocker a ``flow.idle`` names, else the blocker it groups first."""
    top = payload.get("top_blocker")
    item = top.get("item") if isinstance(top, dict) else None
    return _bare(item or payload.get("blocker"))


def _lanes_idle(payload: Mapping[str, object]) -> bool:
    """Whether a ``flow.idle`` says lanes stand free; a record without the count is taken as idle."""
    free = payload.get("free_lanes")
    return not isinstance(free, int) or free > 0


@dataclass(frozen=True)
class _Relief:
    rule: str
    blocker: str
    at: datetime
    payload: dict[str, object]


@dataclass
class ReliefEffect:
    """Follow each relief to the next watch round, and name the ones that left the blocker on top."""

    _pending: _Relief | None = None
    #: The (rule, blocker) pairs found ineffective in the open spell.
    ineffective: set[tuple[str, str]] = field(default_factory=set)
    #: Whether a ``flow.idle`` has named the spell; a relief before that has no round to compare.
    _named: bool = False

    def on_event(self, kind: str, payload: Mapping[str, object], at: datetime) -> dict[str, object] | None:
        """Read one loop event; return the ``flow.relief_ineffective`` payload it brings, if any."""
        if kind in _LIFTED:
            self._pending, self._named = None, False
            if kind == "flow.idle_ended":
                self.ineffective = set()
            return None
        if kind == "flow.relieved":
            self._pending = _pending(payload, at) if self._named else None
            return None
        if kind != "flow.idle":
            return None
        self._named = True
        return self._next_round(payload, at)

    def _next_round(self, payload: Mapping[str, object], at: datetime) -> dict[str, object] | None:
        """Judge the pending relief by the round after it."""
        relief, self._pending = self._pending, None
        if relief is None:
            return None
        if idle_top(payload) != relief.blocker or not _lanes_idle(payload):
            return None
        self.ineffective.add((relief.rule, relief.blocker))
        return _record(relief, payload, at)

    def allows(self, rule: str, blocker: object) -> bool:
        """Whether ``rule`` may act on ``blocker`` again in this spell."""
        return (rule, _bare(blocker)) not in self.ineffective


def _pending(payload: Mapping[str, object], at: datetime) -> _Relief | None:
    """The relief a ``flow.relieved`` names, or None without its rule or blocker."""
    blocker = relieved_blocker(payload)
    rule = str(payload.get("rule") or "")
    if not blocker or not rule:
        return None
    return _Relief(rule, blocker, at, dict(payload))


def _record(relief: _Relief, idle: Mapping[str, object], at: datetime) -> dict[str, object]:
    """The ``flow.relief_ineffective`` payload: the rule, the blocker, and both rounds."""
    return {
        "rule": relief.rule,
        "blocker": relief.blocker,
        "relieved_at": relief.at.isoformat(),
        "found_at": at.isoformat(),
        "rounds": [
            {"event_type": "flow.relieved", "occurred_at": relief.at.isoformat(), "payload": relief.payload},
            {"event_type": "flow.idle", "occurred_at": at.isoformat(), "payload": dict(idle)},
        ],
    }


def relief_marker(rule: str) -> str:
    """The hidden line that ties a lesson issue to the relief rule it is about."""
    return f"<!-- dev-org:relief-lesson rule={rule} -->"


def _open_lesson(board: LessonBoard, rule: str) -> str | None:
    """The number of the open lesson for this rule, if one is open."""
    marker = relief_marker(rule)
    for issue in board.fetch_changes():
        number = str(issue.get("number") or issue.get("external_id") or issue.get("id") or "")
        if marker in str(issue.get("body") or "") and number:
            return number.removeprefix("GH-")
    return None


def _body(record: Mapping[str, object]) -> str:
    """The lesson's body: what happened, the trace excerpt of both rounds, and the marker."""
    excerpt = json.dumps(record.get("rounds"), indent=2, sort_keys=True, default=str)
    return (
        f"The relief `{record['rule']}` acted on {record['blocker']} at {record['relieved_at']}, "
        f"but the next watch round at {record['found_at']} found the same top blocker "
        "with lanes still idle.\n\n"
        f"## Evidence\n\n```json\n{excerpt}\n```\n\n{relief_marker(str(record['rule']))}\n"
    )


def relief_lesson(board: LessonBoard, record: Mapping[str, object]) -> tuple[str, str]:
    """File one ``prio:1`` lesson for an ineffective relief, or comment on the open one for its rule."""
    body = _body(record)
    number = _open_lesson(board, str(record["rule"]))
    if number is not None:
        board.add_issue_comment(number, body)
        return "commented", number
    title = f"Relief {record['rule']} left the lanes idle"[:TITLE_MAX]
    created = board.create_issue(
        title=title, body=body, labels=(*LESSON_LABELS, LESSON_LABEL), milestone=None
    )
    return "filed", str(created)


__all__ = ["INEFFECTIVE", "ReliefEffect", "idle_top", "relief_lesson", "relief_marker", "relieved_blocker"]
