"""Hand a PR the merge pass cannot update on to a step that resolves it (issue #1397).

The merge pass used to write "could not update #N" on every pass and leave
the PR waiting forever. Now a PR whose branch update is refused goes to the
conflict step in the same pass. When the conflict step cannot resolve it, the
PR goes back to its engine with the conflicting hunks. The gateway offers
these operations through the declared ``ConflictHandOff`` contract (issue
#1468), so a gateway that does not offer them is seen, not silently skipped.
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from dev_org.core.merge.steps.merge.conflict_give_up import last_returned, returns_on_head
from dev_org.model.contracts.adapter_contracts.conflict import ConflictHandOff
from dev_org.model.names.branches import is_delivery_branch
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL
from dev_org.model.results.sent_back import DELIVERY_LIMIT, NOT_REBASABLE

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime

    from dev_org.core.merge.steps.merge.model import MergeStatus, PullRequest

    Record = Callable[[str, dict[str, object], str], None]

#: The step names the pass message uses.
CONFLICT_STEP = "the conflict step"
ENGINE_STEP = "its engine"
NO_STEP = "no step (nothing could take it)"
#: The step named for a PR sent back earlier on the head it still has (issue #2889).
ENGINE_HAS_IT = "its engine earlier, on this same head"
#: The step named for a PR no step could take, put in the owner's needs view (issue #3517).
OWNER_STEP = f"the owner ({NEEDS_HUMAN_LABEL}), as no step could take it"
#: The comment that tells the owner why the PR waits for them.
OWNER_NOTE = (
    "This pull request conflicts with main, and no step could take it: the conflict step could not "
    "resolve it, and its branch names no issue an engine could re-deliver. It waits for a person: "
    f"rebase it onto main or close it, then take off `{NEEDS_HUMAN_LABEL}`."
)
#: The note sent back when main refused the update but no hunk could be read.
NO_HUNKS = "the update onto main was refused, but no conflicting hunk could be read; rebase onto main"


def in_conflict(status: MergeStatus | None) -> bool:
    """Whether GitHub says the PR of ``status`` conflicts with main.

    A PR the pass holds still goes to the conflict step when this is true, so
    whoever lifts the hold finds it up to date (issues #3798, #5786).
    """
    return status is not None and "conflict" in status.stuck


def hand_back_unrebasable(gateway: object, pr: str, record: Record) -> str:
    """Send PR ``pr``, which GitHub cannot rebase commit by commit, back to its engine (issue #4727).

    The conflict step is skipped: the branch as a whole has no conflict to resolve.
    """
    if isinstance(gateway, ConflictHandOff) and gateway.return_to_engine(pr=pr, hunks=(NOT_REBASABLE,)):
        message = f"PR #{pr} sent back to {ENGINE_STEP}: GitHub cannot rebase its branch commit by commit"
        record("merge.conflict_returned", {"pr": pr, "step": "engine", "hunks": [NOT_REBASABLE]}, message)
        return ENGINE_STEP
    return _unplaced(pr, record)


def hand_on_any(gateway: object, pr: str, record: Record) -> str:
    """Hand PR ``pr`` on when ``gateway`` offers the conflict steps; otherwise no step takes it."""
    if isinstance(gateway, ConflictHandOff):
        return hand_on(gateway, pr, record)
    return _unplaced(pr, record)


def hand_on(gateway: ConflictHandOff, pr: str, record: Record) -> str:
    """Send PR ``pr`` to the conflict step, or back to its engine; return the step's name."""
    if gateway.resolve_conflict(pr=pr):
        record("merge.conflict_handed", {"pr": pr, "step": "conflict"}, f"PR #{pr} handed to {CONFLICT_STEP}")
        _record_mend_sides(gateway, pr, record)
        return CONFLICT_STEP
    _record_repair_failure(gateway, pr, record)
    # With no hunks found the engine still gets the refused update to redo: the
    # return limit and the same-head count bound the rounds now (issues #1956,
    # #2889), so leaving it with no step only stalled it (PR #3183, issue #3204).
    hunks = tuple(gateway.conflict_hunks(pr=pr)) or (NO_HUNKS,)
    if gateway.return_to_engine(pr=pr, hunks=hunks):
        message = f"PR #{pr} sent back to {ENGINE_STEP} with {len(hunks)} conflicting hunk(s)"
        record("merge.conflict_returned", {"pr": pr, "step": "engine", "hunks": list(hunks)}, message)
        return ENGINE_STEP
    return _unplaced(pr, record)


def hand_back_due(returns: Mapping[str, str], pr: PullRequest, now: datetime) -> bool:
    """Whether PR ``pr``'s conflict is due for another return count on the same head (issue #4435).

    A conflicted PR sent back to its engine on a head that then stops moving is
    otherwise only named on every pass: the same-head guard keeps it from being
    counted again, so the give-up that closes it after three returns never
    fires, and the conflict rule names it after two hours. Once the delivery
    bound has passed since the last return, it is offered again so the count
    can reach the limit and close it before the rule names it.
    """
    if returns_on_head(returns, pr) <= 0:
        return False
    last = last_returned(returns, pr)
    return last is None or now - last >= DELIVERY_LIMIT


def _record_mend_sides(gateway: object, pr: str, record: Record) -> None:
    """Write which hunks of PR ``pr`` kept main's side because a mend wrote them (issue #4243)."""
    kept = getattr(gateway, "mend_sides_kept", None)
    hunks = list(kept(pr=pr)) if callable(kept) else []
    if hunks:
        message = f"PR #{pr} kept main's side of {len(hunks)} hunk(s) a mend wrote on main"
        record("merge.conflict_mend_side", {"pr": pr, "hunks": hunks}, message)


def _record_repair_failure(gateway: object, pr: str, record: Record) -> None:
    """Write which step of PR ``pr``'s repair failed, and why, when it gave up on an error (issue #4356).

    Four repairs failed on a missing package and left only the hand-back in
    the trace, so the cause took a trial in a fresh clone to find (issue #4353).
    """
    read = getattr(gateway, "conflict_repair_failure", None)
    failed = read(pr=pr) if callable(read) else None
    if not failed:
        return
    step = str(failed.get("step") or "")
    reason = str(failed.get("reason") or "")
    message = f"PR #{pr}: the conflict repair failed at {step}: {reason}"
    record("merge.conflict_repair_failed", {"pr": pr, "step": step, "reason": reason}, message)


def _unplaced(pr: str, record: Record) -> str:
    """Write that no step took PR ``pr``."""
    record("merge.conflict_unplaced", {"pr": pr}, f"PR #{pr} could not be updated and no step took it")
    return NO_STEP


def ask_owner(gateway: object, pr: str, record: Record, *, branch: str = "", checked: str = "") -> str | None:
    """Put PR ``pr``, which no step could take, in the owner's needs view; the step's name, or None.

    PR #3486 sat on a diagnosis branch that names no issue, so no engine could
    take it back, and it stayed in conflict for two hours (issue #3517). A PR
    on dev-org's own delivery ``branch`` is never put there: it starts again
    from main or is set aside instead (issue #4497). ``checked`` says which
    check of main found the change missing, and is added to the comment (issue #5074).
    """
    add = getattr(gateway, "add_issue_label", None)
    if not callable(add) or is_delivery_branch(branch):
        return None
    try:
        add(pr, NEEDS_HUMAN_LABEL)
    except RuntimeError, OSError:  # a gateway with no board, or GitHub out of reach
        return None
    comment = getattr(gateway, "add_issue_comment", None)
    if callable(comment):
        # A lost comment must not undo the hand-over; the label and the trace still tell.
        with contextlib.suppress(Exception):
            comment(pr, f"{OWNER_NOTE} {checked}".strip())
    record("merge.conflict_asked", {"pr": pr, "step": "owner"}, f"PR #{pr} handed to {OWNER_STEP}")
    return OWNER_STEP
