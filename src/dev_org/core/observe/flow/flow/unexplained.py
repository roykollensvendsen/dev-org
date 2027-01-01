"""Tell an idle spell a flow rule explains from one no rule explains (issue #4049, epic #3611).

A spell is explained when a relief acted on its blocker, or when the owner-blocker
rule (issue #3990) says only the owner can lift it: Needs you already shows that
spell, so a lesson would learn nothing new. Only the rest become lessons, and a
lesson quotes each spell's skip reasons so the cause can be read off the issue.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.owner_blocker import FIELD as OWNER_FIELD

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

#: The label an idle lesson carries beside the flow lessons' own, so the board can list them.
LESSON_LABEL = "lesson"
#: The rule that names a relief acting on the spell's blocker.
RELIEF_RULE = "relief"
#: The rule that names a spell waiting on the owner alone.
OWNER_RULE = "owner-blocker"
#: The record one idle spell no rule explains writes, once per spell (issue #4347).
UNEXPLAINED = "flow.unexplained"


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


def _relieved(record: Mapping[str, object], blocker: str) -> bool:
    """Whether one ``flow.relieved`` record acted on this blocker."""
    if record.get("event_type") != "flow.relieved":
        return False
    payload = _payload(record)
    spell = payload.get("spell")
    named = spell.get("blocker") if isinstance(spell, dict) else None
    return blocker in {str(named), str(payload.get("blocker"))}


def explaining_rule(records: Iterable[Mapping[str, object]], blocker: str) -> str | None:
    """The flow rule that explains a spell waiting on ``blocker``, or None when none does."""
    for record in records:
        if _relieved(record, blocker):
            return RELIEF_RULE
        if record.get("event_type") == "flow.idle" and _payload(record).get(OWNER_FIELD):
            return OWNER_RULE
    return None


def skip_reasons(idle: Sequence[Mapping[str, object]]) -> list[str]:
    """Each distinct skip reason the spell's ``flow.idle`` records name, in first-seen order."""
    found: list[str] = []
    for record in idle:
        groups = _payload(record).get("groups")
        for group in groups if isinstance(groups, list) else []:
            reasons = group.get("reasons") if isinstance(group, dict) else None
            for reason in reasons if isinstance(reasons, list) else []:
                if str(reason) not in found:
                    found.append(str(reason))
    return found


def unexplained_payload(
    blocker: str, started_at: str, idle: Sequence[Mapping[str, object]]
) -> dict[str, object]:
    """The ``flow.unexplained`` evidence: start, free lanes, waiting issues and skip reasons (issue #4347)."""
    last = _payload(idle[-1]) if idle else {}
    waiting = last.get("waiting")
    return {
        "blocker": blocker,
        "started_at": started_at,
        "free_lanes": last.get("free_lanes"),
        "waiting": list(waiting) if isinstance(waiting, list) else [],
        "skip_reasons": skip_reasons(idle),
    }


__all__ = [
    "LESSON_LABEL",
    "OWNER_RULE",
    "RELIEF_RULE",
    "UNEXPLAINED",
    "explaining_rule",
    "skip_reasons",
    "unexplained_payload",
]
