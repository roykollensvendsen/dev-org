"""Say when an idle spell's top blocker waits on the owner alone (issue #3990, epic #3611).

The flow watch lifts most blockers itself. Two kinds only the owner can lift:
a decision record still proposed, which the ready rule names as
``owner-decision`` in the spell's ``no_relief``, and a pull request in the
protected class, whose skip reason says ``protected``. The watch records the
answer on ``flow.idle`` as ``owner_blocker``, so Needs you shows that spell
and no other. This reads only the spell's payload.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.model.backlog.decision_hold import OWNER_DECISION

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The ``flow.idle`` field that holds why the owner is the blocker.
FIELD = "owner_blocker"
#: The answer for a decision record not yet accepted.
PROPOSED_DECISION = "a proposed decision"
#: The answer for a pull request in the protected class.
PROTECTED_PR = "a protected pull request"


def _top_reasons(spell: Mapping[str, object], item: str) -> list[str]:
    """The skip reasons of the group that waits on ``item``."""
    groups = spell.get("groups")
    for group in groups if isinstance(groups, list) else []:
        if isinstance(group, dict) and group.get("item") == item:
            reasons = group.get("reasons")
            return [str(reason) for reason in reasons] if isinstance(reasons, list) else []
    return []


def owner_blocker(spell: Mapping[str, object]) -> str | None:
    """Why only the owner can lift the spell's top blocker, or None when dev-org may lift it."""
    top = spell.get("top_blocker")
    if not isinstance(top, dict) or not top.get("item"):
        return None
    if str(spell.get("no_relief") or "").startswith(OWNER_DECISION):
        return PROPOSED_DECISION
    item = str(top["item"])
    protected = any("protected" in reason.lower() for reason in _top_reasons(spell, item))
    return PROTECTED_PR if item.startswith("PR ") and protected else None


__all__ = ["FIELD", "PROPOSED_DECISION", "PROTECTED_PR", "owner_blocker"]
