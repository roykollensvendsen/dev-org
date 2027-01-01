"""Whether the operator's approval of a protected pull request still holds (DEL-R22).

A pull request that changes a protected class waits for the operator, who
approves it. The approval holds for the protected changes seen: the merge
state keeps their fingerprint (``PullRequest.protected_digest``). A rebase
onto a moved main that changes none of them gives the same fingerprint and
keeps the approval; any new change to a protected file gives another, and
the pull request waits for a new approval (issue #5976). This module only
decides and names the outcome; it never acts.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dev_org.core.merge.steps.merge.model import PullRequest

#: The skip reason of a protected pull request nobody has approved yet.
WAITS_FOR_OPERATOR = "a PR that changes a protected class waits for the operator and is never armed"
#: The log's line when the approval holds across a push that changed no protected file.
APPROVAL_KEPT = "the operator's approval holds: no protected change moved since it"
#: The log's line when a protected file changed after the approval.
APPROVAL_DROPPED = "a protected file changed after the operator's approval, so it waits for a new one"


def record_approval(approvals: dict[str, str], pr: PullRequest) -> bool:
    """Keep the operator's approval of ``pr`` for the protected changes it now carries.

    Returns False and keeps nothing when the fingerprint is unknown, since an
    approval of unseen changes could never be checked against the next push.
    """
    if not pr.protected_digest:
        return False
    approvals[pr.number] = pr.protected_digest
    return True


def approval_outcome(approvals: dict[str, str], pr: PullRequest) -> str | None:
    """The approval's outcome for ``pr``: :data:`APPROVAL_KEPT`, :data:`APPROVAL_DROPPED`, or None.

    None means the operator has not approved this pull request at all.
    """
    approved = approvals.get(pr.number)
    if not approved:
        return None
    return APPROVAL_KEPT if approved == pr.protected_digest else APPROVAL_DROPPED


__all__ = [
    "APPROVAL_DROPPED",
    "APPROVAL_KEPT",
    "WAITS_FOR_OPERATOR",
    "approval_outcome",
    "record_approval",
]
