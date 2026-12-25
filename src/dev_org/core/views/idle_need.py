"""The open idle spell as one Needs-you line when its blocker waits on the owner (issue #3831, epic #3611).

This name lives on for the ``views@1`` contract; the logic it kept is now the
single reader ``idle_owner``, which ``follow`` and ``views.needs`` both call.
These names re-export it, so a consumer named by the contract (issue #3831)
keeps working.
"""

from __future__ import annotations

from dev_org.core.views.idle_owner import OWNER_WORDS, idle_needs, open_spell, waits_on_owner

__all__ = ["OWNER_WORDS", "idle_needs", "open_spell", "waits_on_owner"]
