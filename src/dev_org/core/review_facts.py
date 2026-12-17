"""The review facts the merge gate decides on, from each reviewer's latest review (issue #1334).

GitHub counts only a reviewer's latest decision: an approval after
"changes requested" from the same person clears the request, and a
dismissed review withdraws that person's vote. A comment-only review is
evidence of a look, never a decision, so it does not replace an earlier
approval or request. Reviews are read in the order GitHub lists them,
oldest first. A review without a known author is its own reviewer.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: States that show a review exists at all.
_PRESENT = frozenset({"APPROVED", "CHANGES_REQUESTED", "COMMENTED", "DISMISSED"})
#: States that replace the same reviewer's earlier decision.
_DECISIVE = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})


def _blocks(review: Mapping[str, object]) -> bool:
    """Whether one review is a blocking finding."""
    state = str(review.get("state") or "").upper()
    return state == "CHANGES_REQUESTED" or (state != "DISMISSED" and bool(review.get("blocking")))


def latest_reviews(reviews: Sequence[Mapping[str, object]]) -> list[Mapping[str, object]]:
    """Each reviewer's latest deciding review; a dismissed one leaves nothing.

    A comment-only review that carries an explicit ``blocking`` flag counts
    as a decision of its own, so a future review mechanism stays heard.
    """
    latest: dict[object, Mapping[str, object]] = {}
    for index, review in enumerate(reviews):
        state = str(review.get("state") or "").upper()
        if state not in _DECISIVE and not _blocks(review):
            continue
        user = review.get("user") or review.get("author")
        latest[user or ("anonymous", index)] = review
    return [review for review in latest.values() if str(review.get("state") or "").upper() != "DISMISSED"]


def review_summary(reviews: Sequence[Mapping[str, object]]) -> tuple[bool, int, int]:
    """Summarise reviews as ``(present, approvals, blocking_findings)``.

    Any review makes a review present; approvals and blocking findings come
    from each reviewer's latest decision only.
    """
    present = any(str(review.get("state") or "").upper() in _PRESENT for review in reviews)
    current = latest_reviews(reviews)
    approvals = sum(1 for review in current if str(review.get("state") or "").upper() == "APPROVED")
    blocking = sum(1 for review in current if _blocks(review))
    return present, approvals, blocking
