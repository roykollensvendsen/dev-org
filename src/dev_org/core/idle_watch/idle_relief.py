"""Tie each relief to the idle spell it ends, as one ``flow.relieved`` (issue #3622, epic #3611).

Two reliefs already act on their own: the groom lane labels a blocker
``ready`` once it passes the ready check (``backlog.blocker_ready``, issue
#3606), and hands an issue to a person after its proposal failed twice
(``backlog.groom_held``, issue #3534). When either acts on the item an open
``flow.idle`` spell names, this records one ``flow.relieved`` with the spell,
the rule that acted, the item, the waiting issues it frees, and the evidence
the rule read. It only reads the events the loop already sent.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The relief event each rule is read from.
RULES = {"backlog.blocker_ready": "blocker_made_ready", "backlog.groom_held": "groom_held"}

#: The fields every ``flow.relieved`` carries.
REQUIRED = ("spell", "rule", "item", "frees", "evidence")

#: The payload fields of each relief event that are its evidence.
_EVIDENCE = {
    "blocker_made_ready": ("ready_check", "failing_reasons"),
    "groom_held": ("kind", "failures", "errors", "error"),
}


class ReliefRecordError(ValueError):
    """A ``flow.relieved`` record lacks a field it must carry."""


def check_relieved(payload: Mapping[str, object]) -> None:
    """Refuse a ``flow.relieved`` payload without its rule, its item, or another required field."""
    missing = [name for name in REQUIRED if name not in payload or payload[name] in (None, "")]
    if missing:
        message = f"flow.relieved payload is missing field(s): {', '.join(missing)}"
        raise ReliefRecordError(message)


def _number(item: str) -> str:
    """The bare number of ``#N``, ``GH-N`` or ``N``; any other item stays as it is."""
    bare = item.removeprefix("GH-").removeprefix("#")
    return bare if bare.isdigit() else item


def relieved(
    event_type: str, payload: Mapping[str, object], spell: Mapping[str, object]
) -> dict[str, object] | None:
    """The ``flow.relieved`` payload when this event relieves the open spell, else None.

    ``spell`` is the open spell's ``flow.idle`` payload.
    """
    rule = RULES.get(event_type)
    item = str(payload.get("external_id") or "")
    blocker = str(spell.get("blocker") or "")
    if rule is None or not item or _number(item) != _number(blocker):
        return None
    record: dict[str, object] = {
        "spell": {"blocker": blocker, "idle_s": spell.get("idle_s"), "waiting": spell.get("waiting")},
        "rule": rule,
        "item": item,
        "frees": _freed(spell, blocker),
        "evidence": {name: payload[name] for name in _EVIDENCE[rule] if name in payload},
    }
    check_relieved(record)
    return record


def _freed(spell: Mapping[str, object], blocker: str) -> list[str]:
    """The waiting issues the spell grouped under the blocker."""
    groups = spell.get("groups")
    if not isinstance(groups, list):
        return []
    for group in groups:
        if isinstance(group, dict) and group.get("item") == blocker:
            return [str(issue) for issue in group.get("issues") or []]
    return []


__all__ = ["REQUIRED", "RULES", "ReliefRecordError", "check_relieved", "relieved"]
