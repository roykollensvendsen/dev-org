"""Hand a PR the merge pass cannot update on to a step that resolves it (issue #1397).

The merge pass used to write "could not update #N" on every pass and leave
the PR waiting forever. Now a PR whose branch update is refused goes to the
conflict step in the same pass. When the conflict step cannot resolve it, the
PR goes back to its engine with the conflicting hunks. The gateway offers
these operations through the declared ``ConflictHandOff`` contract (issue
#1468), so a gateway that does not offer them is seen, not silently skipped.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.gateway.protocol import ConflictHandOff

if TYPE_CHECKING:
    from collections.abc import Callable

    Record = Callable[[str, dict[str, object], str], None]

#: The step names the pass message uses.
CONFLICT_STEP = "the conflict step"
ENGINE_STEP = "its engine"
NO_STEP = "no step (nothing could take it)"
#: The step named for a PR sent back earlier on the head it still has (issue #2889).
ENGINE_HAS_IT = "its engine earlier, on this same head"
#: The note sent back when main refused the update but no hunk could be read.
NO_HUNKS = "the update onto main was refused, but no conflicting hunk could be read; rebase onto main"


def hand_on_any(gateway: object, pr: str, record: Record) -> str:
    """Hand PR ``pr`` on when ``gateway`` offers the conflict steps; otherwise no step takes it."""
    if isinstance(gateway, ConflictHandOff):
        return hand_on(gateway, pr, record)
    return _unplaced(pr, record)


def hand_on(gateway: ConflictHandOff, pr: str, record: Record) -> str:
    """Send PR ``pr`` to the conflict step, or back to its engine; return the step's name."""
    if gateway.resolve_conflict(pr=pr):
        record("merge.conflict_handed", {"pr": pr, "step": "conflict"}, f"PR #{pr} handed to {CONFLICT_STEP}")
        return CONFLICT_STEP
    # With no hunks found the engine still gets the refused update to redo: the
    # return limit and the same-head count bound the rounds now (issues #1956,
    # #2889), so leaving it with no step only stalled it (PR #3183, issue #3204).
    hunks = tuple(gateway.conflict_hunks(pr=pr)) or (NO_HUNKS,)
    if gateway.return_to_engine(pr=pr, hunks=hunks):
        message = f"PR #{pr} sent back to {ENGINE_STEP} with {len(hunks)} conflicting hunk(s)"
        record("merge.conflict_returned", {"pr": pr, "step": "engine", "hunks": list(hunks)}, message)
        return ENGINE_STEP
    return _unplaced(pr, record)


def _unplaced(pr: str, record: Record) -> str:
    """Write that no step took PR ``pr``."""
    record("merge.conflict_unplaced", {"pr": pr}, f"PR #{pr} could not be updated and no step took it")
    return NO_STEP
