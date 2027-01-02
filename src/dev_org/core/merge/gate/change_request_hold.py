"""No merge while the operator's change request is unanswered (GIT-R28, issue #6819).

When the operator's login asks for changes on a pull request dev-org opened,
the next look starts a new attempt on the same branch (issue #6803). Until
that attempt has pushed, the pull request is held, even when its checks are
green: the owner has just sent it back. A review made on the head commit is
newer than the last push, so no push has answered it yet.

Once a push has answered it, the operator's change request no longer blocks
the merge: the new attempt's green checks carry it, as GIT-R28 says. A review
that approves or only comments, and a change request by another login, hold
nothing here; the other gates still weigh them. This module only reads the
reviews the merge pass already has; it never acts.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.merge.gate.review_facts import latest_reviews, review_summary

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: The start of the skip reason of a pull request the operator's change request holds.
HOLD_REASON = "held: the operator asked for changes"


def operator_of(repo: str) -> str:
    """The operator's login: the owner part of ``owner/name``, as the sent-back step reads it."""
    return repo.split("/", maxsplit=1)[0]


def _request_by(reviews: Sequence[Mapping[str, object]], owner: str) -> Mapping[str, object] | None:
    """The owner's latest deciding review when it asks for changes, else None."""
    if not owner:
        return None
    for review in latest_reviews(reviews):
        by_owner = str(review.get("user") or review.get("author") or "") == owner
        if by_owner and str(review.get("state") or "").upper() == "CHANGES_REQUESTED":
            return review
    return None


def _answered(review: Mapping[str, object], head_sha: str) -> bool:
    """Whether a push came after the review: it was made on another commit than the head."""
    commit = str(review.get("commit_id") or "")
    return bool(head_sha and commit) and commit != head_sha


def hold_reason(reviews: Sequence[Mapping[str, object]], head_sha: str, owner: str) -> str:
    """The skip reason naming the owner's unanswered change request, or ``""`` when nothing holds."""
    review = _request_by(reviews, owner)
    if review is None or _answered(review, head_sha):
        return ""
    when = str(review.get("submitted_at") or "an unknown time")
    commit = str(review.get("commit_id") or "")[:8] or "an unknown commit"
    return f"{HOLD_REASON} in a review at {when} on {commit}, and no push has answered it yet"


def review_gate_facts(
    reviews: Sequence[Mapping[str, object]], head_sha: str, owner: str
) -> dict[str, object]:
    """The review facts of one pull request snapshot, with the operator's hold.

    ``blocking_findings`` leaves out the operator's change request once a push
    has answered it, so the pull request may merge again when its checks are green.
    """
    present, approvals, blocking = review_summary(reviews)
    review = _request_by(reviews, owner)
    if review is not None and _answered(review, head_sha):
        blocking -= 1
    return {
        "review_present": present,
        "approvals": approvals,
        "blocking_findings": blocking,
        "change_request": hold_reason(reviews, head_sha, owner),
    }


__all__ = ["HOLD_REASON", "hold_reason", "operator_of", "review_gate_facts"]
