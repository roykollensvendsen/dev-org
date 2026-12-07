"""Labels: the one place dev-org's own label names stand (BOARD-R9).

The board table of BOARD-R9 is a closed list: the loop may let only
these labels change what it does, and each name is written here once.
Modules that read or write a label import its name from here and keep
their historical module-level alias where a caller already imports it
from there, so the strings can never drift apart between the selector,
the delivery runner, the comment writer and the split carry-out.
"""

from __future__ import annotations

#: A change to deliver. The loop may pick it once it is ready.
TYPE_DELIVERY_LABEL = "type:delivery"

#: An outcome that collects slices. Never delivered itself.
TYPE_EPIC_LABEL = "type:epic"

#: The operator's go: the loop may pick this slice.
READY_LABEL = "ready"

#: Waits for the operator, who must answer first.
NEEDS_HUMAN_LABEL = "needs:human"

#: Ran out of time. Must be split before more work runs.
NEEDS_SPLIT_LABEL = "needs:split"

#: Unfinished work kept as a draft. Never merged as it is.
PARTIAL_LABEL = "partial"

__all__ = [
    "NEEDS_HUMAN_LABEL",
    "NEEDS_SPLIT_LABEL",
    "PARTIAL_LABEL",
    "READY_LABEL",
    "TYPE_DELIVERY_LABEL",
    "TYPE_EPIC_LABEL",
]
