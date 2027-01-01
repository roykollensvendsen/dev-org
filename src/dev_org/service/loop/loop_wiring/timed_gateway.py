"""The merge pass's gateway, its conflict work counted apart from arming (issue #4404).

The arming walk repairs conflicts and sends pull requests back to their engine
as it goes. Timed only as a whole, that work would all count as arming.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.merge.gate import merge_pass_clock

if TYPE_CHECKING:
    from collections.abc import Sequence


class TimedGateway(GatewayService):
    """The gateway service; each conflict operation reports its seconds to the running pass."""

    def resolve_conflict(self, *, pr: str) -> bool:
        """Resolve PR ``pr``'s conflict, counted as conflict repair."""
        return merge_pass_clock.timed("conflict_repair", super().resolve_conflict)(pr=pr)

    def conflict_hunks(self, *, pr: str) -> Sequence[object]:
        """Read PR ``pr``'s conflicting hunks, counted as conflict repair."""
        return merge_pass_clock.timed("conflict_repair", super().conflict_hunks)(pr=pr)

    def return_to_engine(self, *, pr: str, hunks: Sequence[object]) -> bool:
        """Send PR ``pr`` back to its engine, counted as a hand-back."""
        return merge_pass_clock.timed("hand_back", super().return_to_engine)(pr=pr, hunks=hunks)
