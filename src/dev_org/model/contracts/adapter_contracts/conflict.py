"""The conflict hand-off contract the merge pass reads (issues #1397, #1468, #3691).

The core defines what it needs from a gateway that takes a conflicting pull
request (ADR-DEV-043), so the merge pass never imports the gateway layer.
The GitHub gateway fulfils it, and ``dev_org.adapters.gateway.protocol`` re-exports it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Sequence


@runtime_checkable
class ConflictHandOff(Protocol):
    """Where the merge pass sends a pull request it cannot update (issues #1397, #1468).

    The conflict step may resolve it; otherwise its conflicting hunks go back
    to the engine that wrote it. A gateway that cannot do a step answers
    False or no hunks, so the pass records that no step took the PR.
    """

    def resolve_conflict(self, *, pr: str) -> bool:
        """Resolve PR ``pr``'s conflict; False when nothing could."""
        ...

    def conflict_hunks(self, *, pr: str) -> Sequence[object]:
        """The hunks of PR ``pr`` that conflict with the base branch."""
        ...

    def return_to_engine(self, *, pr: str, hunks: Sequence[object]) -> bool:
        """Send PR ``pr`` back to its engine with ``hunks``; False when nothing could."""
        ...
