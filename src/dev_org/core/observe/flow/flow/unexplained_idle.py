"""An unexplained idle spell files one lesson issue, or comments on the open one (epic #3611).

The idle watch (issue #3613) records ``flow.idle`` once lanes have stood free
past its limit while ready issues wait, and a relief that acts on the item
most waited on records ``flow.relieved`` (issue #3622). :class:`UnexplainedIdle`
reads those events as the loop sends them. When a named spell ends, or
outlasts a second limit, with no rule that explains it, it asks
:func:`~dev_org.core.observe.flow.flow.lesson.decide` what is due: one ``prio:1`` lesson
issue with the spell's ``flow.idle`` records and their skip reasons, a comment
on the lesson already open for the same item, or nothing for a spell a rule
explains or one too short. A spell is acted on once, however many passes see
it, so a new variant of a stall becomes a known rule.

Before that decision, a spell no rule explains also keeps its evidence as one
``flow.unexplained`` record in :attr:`UnexplainedIdle.records` (issue #4347):
its start, free lanes, waiting issues and skip reasons. A second comes only
after a ``flow.idle_ended`` says the lanes were busy again.

It files through the board contract of ``response.py``; the caller chooses the
adapter (ADR-DEV-012). The loop wiring in ``stall_facts.py`` builds it around
the board and hands its events on.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.lesson import GRACE, decide, open_idle_lessons
from dev_org.core.observe.flow.flow.relief_effect import INEFFECTIVE, ReliefEffect, relief_lesson
from dev_org.core.observe.flow.flow.response import LESSON_LABELS
from dev_org.core.observe.flow.flow.unexplained import (
    LESSON_LABEL,
    UNEXPLAINED,
    explaining_rule,
    unexplained_payload,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from dev_org.core.observe.flow.flow.response import LessonBoard


@dataclass
class _Spell:
    """One named spell the lesson waits on: its ``flow.idle`` records and when it was named."""

    item: str
    named_at: datetime
    start: datetime
    records: list[dict[str, object]] = field(default_factory=list)
    #: The sent-back pull requests the spell's issues wait on, bare (issue #4006).
    sent_back: frozenset[str] = frozenset()
    #: The bare top blocker the spell names beside its reason, such as ``863`` (issue #4062).
    top: str = ""


def _bare(item: object) -> str:
    """An item without its ``#`` or ``GH-``: the relief writes ``3325`` where the spell says ``#3325``."""
    return str(item).removeprefix("#").removeprefix("GH-")


def _relieved_items(payload: Mapping[str, object]) -> set[str]:
    """The bare items a ``flow.relieved`` acted on: its spell's blocker, or the blocker it passed over."""
    spell = payload.get("spell")
    named = spell.get("blocker") if isinstance(spell, dict) else None
    return {_bare(item) for item in (named, payload.get("blocker"), payload.get("item")) if item}


def _top(payload: Mapping[str, object]) -> str:
    """The bare item of the top blocker a ``flow.idle`` names, or nothing."""
    top = payload.get("top_blocker")
    return _bare(top.get("item") or "") if isinstance(top, dict) else ""


def _relieves(spell: _Spell, payload: Mapping[str, object]) -> bool:
    """Whether a ``flow.relieved`` acts on the spell's item, or releases one of its sent-back PRs."""
    pr = str(payload.get("pr") or "")
    items = _relieved_items(payload)
    return bool({_bare(spell.item), spell.top} & items) or pr in spell.sent_back


def _sent_back(payload: Mapping[str, object]) -> frozenset[str]:
    """The bare numbers of the ``PR #N`` a ``flow.idle`` names as sent back."""
    named = payload.get("sent_back")
    items = named if isinstance(named, list) else []
    return frozenset(str(item).removeprefix("PR #") for item in items)


def _at(payload: Mapping[str, object], at: datetime) -> dict[str, object]:
    return {"event_type": "flow.idle", "occurred_at": at.isoformat(), "payload": dict(payload)}


class UnexplainedIdle:
    """Turn each idle spell that no rule explains into one lesson issue or one comment."""

    def __init__(self, *, board: LessonBoard, grace: timedelta = GRACE) -> None:
        """Bind the watch to the board it files through."""
        self._board = board
        self._grace = grace
        self._spell: _Spell | None = None
        self.acted: dict[str, str] = {}
        #: The last lesson acted on: ``action`` (filed or commented), ``subject`` and ``issue``.
        self.last: dict[str, str] = {}
        #: The bare items a relief already acted on, so a spell named after its relief is explained.
        self._relieved: set[str] = set()
        #: Follows each relief to the next round (issue #4072).
        self.effect = ReliefEffect()
        #: Records for the caller to write, such as ``flow.relief_ineffective``.
        self.records: list[tuple[str, dict[str, object]]] = []
        #: Whether this spell's ``flow.unexplained`` is written; cleared once the lanes are busy again.
        self._noted = False

    def on_event(self, kind: str, payload: Mapping[str, object], at: datetime) -> str | None:
        """Read one loop event at ``at``; return the issue filed or commented on, if any."""
        number = self._read(kind, payload, at)
        if kind == "flow.idle_ended":
            self._noted = False  # the lanes are busy again, so a new spell may be recorded
        return number

    def _read(self, kind: str, payload: Mapping[str, object], at: datetime) -> str | None:
        ineffective = self.effect.on_event(kind, payload, at)
        if ineffective is not None:
            self.records.append((INEFFECTIVE, ineffective))
            action, number = relief_lesson(self._board, ineffective)
            self.last = {"action": action, "subject": str(ineffective["blocker"]), "issue": number}
            self.last["rule"] = str(ineffective["rule"])
            return number
        if kind == "flow.idle":
            self._named(payload, at)
            return None
        if kind == "flow.relieved":
            self._relieved |= _relieved_items(payload)
        if kind == "flow.idle_ended":
            self._relieved = set()
        if self._spell is None:
            return None
        if kind == "flow.relieved":
            if _relieves(self._spell, payload):
                self._spell = None
            return None
        if kind == "flow.idle_ended" or at - self._spell.named_at >= self._grace:
            spell, self._spell = self._spell, None
            return self._act(spell, at)
        return None

    def _named(self, payload: Mapping[str, object], at: datetime) -> None:
        item = str(payload.get("blocker") or "")
        if not item or {_bare(item), _top(payload)} & self._relieved:
            return
        if self._spell is not None and self._spell.item == item:
            self._spell.records.append(_at(payload, at))
            return
        idle_s = payload.get("idle_s")
        start = at - timedelta(seconds=float(idle_s) if isinstance(idle_s, int | float) else 0.0)
        self._spell = _Spell(item, at, start, [_at(payload, at)], _sent_back(payload), _top(payload))

    def _act(self, spell: _Spell, at: datetime) -> str | None:
        key = f"{spell.item}@{spell.start.isoformat()}"
        if key in self.acted:
            return self.acted[key]
        self._note_unexplained(spell)
        decision = decide(spell.records, self._board.fetch_changes(), self._grace, at)
        if decision is None:
            return None
        body = str(decision["body"])
        if decision["action"] == "comment":
            number, action = str(decision["issue"]), "commented"
            self._board.add_issue_comment(number, body)
        else:
            title = str(decision["title"])
            labels = (*LESSON_LABELS, LESSON_LABEL)
            number = self._board.create_issue(title=title, body=body, labels=labels, milestone=None)
            action = "filed"
        self.acted[key] = number
        self.last = {"action": action, "subject": spell.item, "issue": str(number)}
        return number

    def _note_unexplained(self, spell: _Spell) -> None:
        """Keep one ``flow.unexplained`` for a spell no rule explains, once until the lanes are busy."""
        if self._noted or explaining_rule(spell.records, spell.item) is not None:
            return
        self._noted = True
        self.records.append(
            (UNEXPLAINED, unexplained_payload(spell.item, spell.start.isoformat(), spell.records))
        )


__all__ = ["GRACE", "UnexplainedIdle", "open_idle_lessons"]
