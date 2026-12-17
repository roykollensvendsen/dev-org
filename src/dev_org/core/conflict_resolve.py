"""Hand a PR the merge pass cannot update on to a step that resolves it (issue #1397).

The merge pass used to write "could not update #N" on every pass and leave
the PR waiting forever. Now a PR whose branch update is refused goes to the
conflict step in the same pass. When the conflict step cannot resolve it, the
PR goes back to its engine with the conflicting hunks. The gateway offers
these operations; the core only asks for them by name, as it does for the
branch update itself.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: The step names the pass message uses.
CONFLICT_STEP = "the conflict step"
ENGINE_STEP = "its engine"
NO_STEP = "no step (nothing could take it)"


def hand_on(gateway: object, pr: str, record: Callable[[str, dict[str, object], str], None]) -> str:
    """Send PR ``pr`` to the conflict step, or back to its engine; return the step's name."""
    resolve = getattr(gateway, "resolve_conflict", None)
    if callable(resolve) and resolve(pr=pr):
        record("merge.conflict_handed", {"pr": pr, "step": "conflict"}, f"PR #{pr} handed to {CONFLICT_STEP}")
        return CONFLICT_STEP
    hunks_of = getattr(gateway, "conflict_hunks", None)
    hunks = tuple(hunks_of(pr=pr)) if callable(hunks_of) else ()
    send_back = getattr(gateway, "return_to_engine", None)
    if callable(send_back) and send_back(pr=pr, hunks=hunks):
        message = f"PR #{pr} sent back to {ENGINE_STEP} with {len(hunks)} conflicting hunk(s)"
        record("merge.conflict_returned", {"pr": pr, "step": "engine", "hunks": list(hunks)}, message)
        return ENGINE_STEP
    record("merge.conflict_unplaced", {"pr": pr}, f"PR #{pr} could not be updated and no step took it")
    return NO_STEP
