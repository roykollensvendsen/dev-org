"""The idle spell Needs you follows, read one record at a time (issues #3826, #4157, epic #3611).

The flow watch records ``flow.idle`` when lanes stand free while ready issues
wait, naming the item most of them wait on. Needs you shows that spell only
when its top blocker waits on the owner's own decision: the watch says so in
``owner_blocker`` (issue #3990), and older records say it in their skip
reasons. ``flow.idle_ended`` ends the spell; a relief or a lesson that acts on
its blocker hands it to dev-org. ``note_spell`` is the one step a reader calls
for every record, so the spell is known after a single pass.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The journal events an idle spell is opened, ended, relieved and lessoned by (epic #3611).
IDLE_OPENS = "flow.idle"
IDLE_ENDS = "flow.idle_ended"
IDLE_RELIEVED = "flow.relieved"
IDLE_LESSONS = frozenset({"flow.lesson_filed", "flow.lesson_commented"})

#: The ``flow.idle`` field where the flow watch names why only the owner can lift the blocker (issue #3990).
OWNER_BLOCKER = "owner_blocker"
#: Words in a skip reason that say the item waits on the owner's own decision (issue #3826).
OWNER_WORDS = ("human decision", "needs:human", "protected", "proposed decision", "decision record")


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    """A record's payload, or an empty one when it has none."""
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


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
    return any(word in words for word in OWNER_WORDS)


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
    """True when a relief or a lesson record acts on the spell's blocker."""
    payload = _payload(record)
    spell = payload.get("spell")
    named = spell.get("blocker") if isinstance(spell, dict) else None
    items = {str(i).removeprefix("GH-") for i in (named, payload.get("blocker"), payload.get("item")) if i}
    items |= {f"#{i}" for i in items if str(i).isdigit()}
    return blocker in items or str(payload.get("subject") or "") == blocker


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


def spell_need_line(spell: Mapping[str, object]) -> str:
    """One open idle spell on the owner as a Needs you line: its blocker, who waits, and its age."""
    waiting = f"{spell['count']} issues wait on your decision"
    return f"{spell['blocker']}  lanes idle: {waiting}, {spell['age_minutes']} min"


def spell_count_words(count: int) -> str:
    """How many idle spells wait on the owner, said before their list (BOX-R4)."""
    return "1 idle spell waits on you" if count == 1 else f"{count} idle spells wait on you"


__all__ = [
    "IDLE_ENDS",
    "IDLE_LESSONS",
    "IDLE_OPENS",
    "IDLE_RELIEVED",
    "OWNER_BLOCKER",
    "OWNER_WORDS",
    "note_spell",
    "spell_count_words",
    "spell_need_line",
]
