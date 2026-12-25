"""The open idle spells that wait on the owner, as Needs-you needs (epic #3611).

The flow watch records ``flow.idle`` when lanes stand free while ready issues
wait, naming the item most of them wait on as ``top_blocker``. Most such
items are dev-org's own work and stay out of Needs you, which means "you are
the blocker". A spell waits on the owner when the watch says so in
``owner_blocker`` (a proposed decision record or a protected pull request,
issue #3990), or a skip reason names the owner's own decision, or the caller
names an item it holds (``owner_items``). ``flow.idle_ended`` ends the spell;
a relief or a lesson that acts on its blocker hands it to dev-org.

``note_spell`` is the one step a reader calls for every record, so the open
spell is known after a single pass (issue #3826). ``idle_needs`` turns the
open spells into one need each for Needs you. ``views.needs`` reads the spell
through ``note_spell``; ``follow`` reads the needs through ``idle_needs``, so
the printed ``dev-org needs`` block and the terminal view agree.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

#: The journal events an idle spell is opened, ended, relieved and lessoned by.
IDLE_OPENS = "flow.idle"
IDLE_ENDS = "flow.idle_ended"
IDLE_RELIEVED = "flow.relieved"
IDLE_LESSONS = frozenset({"flow.lesson_filed", "flow.lesson_commented"})

#: The ``flow.idle`` field where the flow watch names why only the owner can lift the blocker (issue #3990).
OWNER_BLOCKER = "owner_blocker"
#: Words in a skip reason that say the item waits on the owner's own decision (issue #3826).
OWNER_WORDS = re.compile(
    r"needs:human|human decision|the owner|protected|decision record|"
    r"ADR-DEV-\d+|policy or mandate|proposed decision",
    re.IGNORECASE,
)
_NUMBER = re.compile(r"#(\d+)")


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    """A record's payload, or an empty one when it has none."""
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


def _number(text: object) -> str | None:
    """The number an item names, ``#N``, ``PR #N`` or ``GH-N``, or None."""
    found = _NUMBER.search(str(text or "").replace("GH-", "#"))
    return None if found is None else found.group(1)


def _top_group(payload: Mapping[str, object]) -> Mapping[str, object]:
    """The group of the spell's top blocker, else its first group; empty when it has none."""
    raw = payload.get("groups")
    groups = [g for g in raw if isinstance(g, dict)] if isinstance(raw, list) else []
    top = payload.get("top_blocker")
    wanted = top.get("item") if isinstance(top, dict) else payload.get("blocker")
    return next((g for g in groups if g.get("item") == wanted), groups[0] if groups else {})


def _waits_on_owner(group: Mapping[str, object]) -> bool:
    """True when a reason of the group says it waits on the owner's own decision."""
    reasons = group.get("reasons")
    words = " ".join(str(r) for r in reasons).lower() if isinstance(reasons, list) else ""
    return bool(OWNER_WORDS.search(words))


def _spell_start(record: Mapping[str, object]) -> object:
    """When the spell began: the record's time less the idle seconds it names."""
    idle_s = _payload(record).get("idle_s")
    try:
        at = datetime.fromisoformat(str(record.get("occurred_at") or ""))
    except ValueError:
        return record.get("occurred_at")
    seconds = float(idle_s) if isinstance(idle_s, int | float) else 0.0
    return (at - timedelta(seconds=seconds)).isoformat()


def _opened_spell(record: Mapping[str, object], spell: dict[str, object] | None) -> dict[str, object]:
    """The spell a ``flow.idle`` names; a repeat for the same blocker keeps the first one."""
    payload = _payload(record)
    group = _top_group(payload)
    blocker = str(group.get("item") or payload.get("blocker") or "")
    if spell is not None and spell["blocker"] == blocker:
        return spell
    issues = group.get("issues")
    count = len(issues) if isinstance(issues, list) else 0
    return {
        "blocker": blocker,
        "count": count,
        # The flow watch names an owner-only blocker itself (issue #3990); older records by their words.
        "owner": bool(payload.get(OWNER_BLOCKER)) or _waits_on_owner(group),
        "since": _spell_start(record),
    }


def _acted_on(record: Mapping[str, object], blocker: str) -> bool:
    """True when a relief or a lesson record acts on the spelling's blocker.

    ``blocker`` is the spelling's blocker, with or without its ``#``; the
    record's items are compared by number, since the spelling names ``#3600``
    where a relief may name ``GH-3600`` or ``PR #3600``.
    """
    payload = _payload(record)
    spell = payload.get("spell")
    named = spell.get("blocker") if isinstance(spell, dict) else None
    acted = (payload.get("item"), payload.get("subject"), named)
    numbers = {number for number in (_number(item) for item in acted) if number}
    return blocker in numbers or (_number(blocker) or "") in numbers


def note_spell(spell: dict[str, object] | None, record: Mapping[str, object]) -> dict[str, object] | None:
    """The open spell after one record: opened, ended, or put aside by a rule or a lesson."""
    kind = record.get("event_type")
    if kind == IDLE_OPENS:
        return _opened_spell(record, spell)
    if spell is None or kind == IDLE_ENDS:
        return None
    if kind != IDLE_RELIEVED and kind not in IDLE_LESSONS:
        return spell
    return {**spell, "acted": True} if _acted_on(record, str(spell["blocker"])) else spell


def open_spell(records: Iterable[Mapping[str, object]]) -> Mapping[str, object] | None:
    """The ``flow.idle`` record of the spell still open after the last record, or None."""
    spell: Mapping[str, object] | None = None
    for record in records:
        kind = record.get("event_type")
        if kind == IDLE_OPENS:
            spell = record
        elif spell is not None and kind in (*IDLE_LESSONS, IDLE_RELIEVED, IDLE_ENDS):
            ended = kind == IDLE_ENDS or _acted_on(record, str(_blocker_number(spell) or ""))
            spell = None if ended else spell
    return spell


def _top(spell: Mapping[str, object]) -> Mapping[str, object] | None:
    top = _payload(spell).get("top_blocker")
    return top if isinstance(top, dict) and top.get("item") else None


def _blocker_number(spell: Mapping[str, object]) -> str | None:
    top = _top(spell)
    return _number(top.get("item") if top else _payload(spell).get("blocker"))


def _reasons(spell: Mapping[str, object], item: str) -> list[str]:
    """The skip reasons the spelling grouped under ``item``."""
    groups = _payload(spell).get("groups")
    found = (
        [g for g in groups if isinstance(g, dict) and g.get("item") == item]
        if isinstance(groups, list)
        else []
    )
    reasons = found[0].get("reasons") if found else None
    return [str(reason) for reason in reasons] if isinstance(reasons, list) else []


def waits_on_owner(spell: Mapping[str, object], owner_items: Iterable[str] = ()) -> bool:
    """True when the spelling's top blocker waits on a decision only the owner makes.

    ``owner_items`` are items the caller knows the owner holds, such as a pull
    request labelled ``needs:human``; otherwise a skip reason must say so.
    """
    top = _top(spell)
    if top is None:
        return False
    if _payload(spell).get(OWNER_BLOCKER):
        return True
    item = str(top["item"])
    if _number(item) in {_number(held) for held in owner_items}:
        return True
    return any(OWNER_WORDS.search(reason) for reason in _reasons(spell, item))


def _age_minutes(spell: Mapping[str, object], read_at: datetime) -> int:
    """Whole minutes since the spelling began: its record's time less the idle time it had then."""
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
    """The open spells that wait on the owner as one need each: ``blocker``, ``count``, ``age_minutes``.

    ``owner_items`` are items the caller knows the owner holds (such as a pull
    request labelled ``needs:human``); without one, a spelling must say so in
    its ``owner_blocker`` or a skip reason.
    """
    spell = open_spell(records)
    if spell is None or not waits_on_owner(spell, owner_items):
        return []
    top = _top(spell) or {}
    count = top.get("count")
    return [
        {
            "blocker": str(top.get("item")),
            "count": count if isinstance(count, int) else 0,
            "age_minutes": _age_minutes(spell, read_at),
        }
    ]


__all__ = [
    "IDLE_ENDS",
    "IDLE_LESSONS",
    "IDLE_OPENS",
    "IDLE_RELIEVED",
    "OWNER_BLOCKER",
    "OWNER_WORDS",
    "idle_needs",
    "note_spell",
    "open_spell",
    "waits_on_owner",
]
