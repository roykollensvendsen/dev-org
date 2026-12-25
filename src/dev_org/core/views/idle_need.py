"""Show an open idle spell in Needs you only when the owner blocks it (issue #3831, epic #3611).

The flow watch records ``flow.idle`` when lanes stand free while ready
issues wait, with the item most of them wait on as ``top_blocker``. Most
such items are dev-org's own work and stay out of Needs you, which means
"you are the blocker". A spell shows as one Needs you line only when its top
blocker waits on a decision only the owner makes: a decision record not yet
accepted, an issue labelled ``needs:human``, or a protected pull request.
The line leaves once ``flow.idle_ended`` ends the spell, or a
``flow.relieved`` or a lesson record (``flow.lesson_filed``,
``flow.lesson_commented``) acts on its blocker: the watch has taken it on.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

#: Words in a skip reason that say the item waits on the owner's own decision.
OWNER_WORDS = re.compile(
    r"needs:human|human decision|the owner|protected|decision record|ADR-DEV-\d+|policy or mandate",
    re.IGNORECASE,
)
#: The records that close an open spell.
_ENDS = frozenset({"flow.idle_ended", "flow.relieved", "flow.lesson_filed", "flow.lesson_commented"})
_NUMBER = re.compile(r"#(\d+)")
#: The ``flow.idle`` field that says yes or no to "only the owner can lift the blocker" (issue #3642).
OWNER_DECISION = "owner_decision"
#: The ``flow.idle`` field that says in words why only the owner can lift it (issue #3990).
OWNER_REASON = "owner_blocker"


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


def owner_says(payload: Mapping[str, object]) -> bool | None:
    """The spell's own yes or no on whether only the owner can lift its blocker; None when silent."""
    said = payload.get(OWNER_DECISION)
    return said if isinstance(said, bool) else None


def described(payload: Mapping[str, object]) -> dict[str, str]:
    """The blocker's ``title`` and the ``reason`` in plain words, each only when the spell names it."""
    top = payload.get("top_blocker")
    title = top.get("title") if isinstance(top, dict) else None
    reason = payload.get(OWNER_REASON)
    found = {"title": title, "reason": f"waits on {reason}" if isinstance(reason, str) else None}
    return {key: str(value) for key, value in found.items() if value}


def _number(text: object) -> str | None:
    """The number an item names, ``#N``, ``PR #N`` or ``GH-N``, or None."""
    found = _NUMBER.search(str(text or "").replace("GH-", "#"))
    return None if found is None else found.group(1)


def _relieves(payload: Mapping[str, object], blocker: str | None) -> bool:
    """True when a ``flow.relieved`` or a lesson record acts on the spell's blocker."""
    spell = payload.get("spell")
    named = spell.get("blocker") if isinstance(spell, dict) else None
    acted = (payload.get("item"), payload.get("subject"), named)
    return blocker is not None and blocker in {_number(item) for item in acted}


def open_spell(records: Iterable[Mapping[str, object]]) -> Mapping[str, object] | None:
    """The ``flow.idle`` record of the spell still open after the last record, or None."""
    spell: Mapping[str, object] | None = None
    for record in records:
        kind = record.get("event_type")
        if kind == "flow.idle":
            spell = record
        elif spell is not None and kind in _ENDS:
            ended = kind == "flow.idle_ended" or _relieves(_payload(record), _blocker_number(spell))
            spell = None if ended else spell
    return spell


def _top(spell: Mapping[str, object]) -> Mapping[str, object] | None:
    top = _payload(spell).get("top_blocker")
    return top if isinstance(top, dict) and top.get("item") else None


def _blocker_number(spell: Mapping[str, object]) -> str | None:
    top = _top(spell)
    return _number(top.get("item") if top else _payload(spell).get("blocker"))


def _reasons(spell: Mapping[str, object], item: str) -> list[str]:
    """The skip reasons the spell grouped under ``item``."""
    groups = _payload(spell).get("groups")
    found = (
        [g for g in groups if isinstance(g, dict) and g.get("item") == item]
        if isinstance(groups, list)
        else []
    )
    reasons = found[0].get("reasons") if found else None
    return [str(reason) for reason in reasons] if isinstance(reasons, list) else []


def waits_on_owner(spell: Mapping[str, object], owner_items: Iterable[str] = ()) -> bool:
    """True when the spell's top blocker waits on a decision only the owner makes.

    ``owner_items`` are items the caller knows the owner holds, such as a pull
    request labelled ``needs:human``; otherwise a skip reason must say so.
    """
    top = _top(spell)
    if top is None:
        return False
    said = owner_says(_payload(spell))
    if said is not None:
        return said
    if _payload(spell).get(OWNER_REASON):
        return True
    item = str(top["item"])
    if _number(item) in {_number(held) for held in owner_items}:
        return True
    return any(OWNER_WORDS.search(reason) for reason in _reasons(spell, item))


def _age_minutes(spell: Mapping[str, object], read_at: datetime) -> int:
    """Whole minutes since the spell began: its record's time less the idle time it had then."""
    try:
        written = datetime.fromisoformat(str(spell.get("occurred_at") or ""))
    except ValueError:
        return 0
    if written.tzinfo is None:
        written = written.replace(tzinfo=read_at.tzinfo)
    idle_s = _payload(spell).get("idle_s")
    began = written - timedelta(seconds=float(idle_s) if isinstance(idle_s, int | float) else 0.0)
    return max(0, int((read_at - began).total_seconds() // 60))


def idle_needs(
    records: Sequence[Mapping[str, object]], read_at: datetime, owner_items: Iterable[str] = ()
) -> list[dict[str, object]]:
    """The open spell as one need, ``item``, ``count`` and ``age_minutes``, when the owner blocks it."""
    spell = open_spell(records)
    if spell is None or not waits_on_owner(spell, owner_items):
        return []
    top = _top(spell) or {}
    count = top.get("count")
    return [
        {
            "item": str(top.get("item")),
            "count": count if isinstance(count, int) else 0,
            "age_minutes": _age_minutes(spell, read_at),
            **described(_payload(spell)),
        }
    ]


__all__ = [
    "OWNER_DECISION",
    "OWNER_WORDS",
    "described",
    "idle_needs",
    "open_spell",
    "owner_says",
    "waits_on_owner",
]
