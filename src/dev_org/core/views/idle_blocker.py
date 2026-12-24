"""Tell whether an idle spell's top blocker is the owner's own decision (issue #3956, epic #3611).

The idle watch records ``flow.idle`` with the item most waiting issues wait on
as ``top_blocker``. Needs you shows the spell only when that blocker is of kind
``decision`` (a decision the owner has not yet accepted, as in issue #3493) or
carries the ``needs:human`` label. Any other blocker is the watch's job and
shows nothing. The spell is read from its own records only, so a long log
still draws at once.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The records that open, relieve and end an idle spell; Needs you reads no other kind for it.
SPELL_RECORDS = frozenset({"flow.idle", "flow.relieved", "flow.idle_ended"})

#: The blocker kinds that wait on the owner's own decision.
OWNER_KINDS = frozenset({"decision"})

#: The label that hands an item to the owner.
OWNER_LABEL = "needs:human"


def _words(value: object) -> list[str]:
    """A label list as lower-case strings; anything else gives none."""
    return [str(word).lower() for word in value] if isinstance(value, list) else []


def owner_blocker(payload: Mapping[str, object]) -> bool:
    """True when the spell's top blocker is of kind ``decision`` or carries ``needs:human``."""
    top = payload.get("top_blocker")
    if not isinstance(top, dict):
        return False
    if str(top.get("kind") or "").lower() in OWNER_KINDS:
        return True
    return OWNER_LABEL in _words(top.get("labels"))


__all__ = ["OWNER_KINDS", "OWNER_LABEL", "SPELL_RECORDS", "owner_blocker"]
