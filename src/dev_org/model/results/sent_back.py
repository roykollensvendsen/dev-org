"""What a sent-back pull request looks like, shared by the loop and its GitHub adapter (issue #1975).

The review retry (``core.review_retry``) decides what to do with a pull
request a person sent back; the GitHub adapter (``gateway.github_sent_back``)
reads the reviews and reports them. Both need the same plain value types,
event names and the rule for which review asks for changes. They live here,
in the core's common layer, so the adapter never imports the loop's rules
upward (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The heading the review's text is put under in the retry's brief.
REVIEW_HEADING = "## Review to answer"
#: The event a person's change request writes when it goes back to the engine.
REVIEW_EVENT = "loop.retry_after_review"
#: The event a conflict with main writes when it goes back to the engine.
CONFLICT_EVENT = "loop.retry_after_conflict"
#: The event a person's ``likeness:no`` writes when the PR goes back to the engine (issue #2191).
LIKENESS_EVENT = "loop.retry_after_likeness"
#: The hidden line the merge pass's likeness send-back comment carries, with the head it was made on.
LIKENESS_MARK = "<!-- dev-org:likeness-return head="
#: The heading the person's likeness comment is put under in the re-delivery's brief.
LIKENESS_HEADING = "## Likeness to fix"
#: How long one delivery may take; a return counts again only once this has passed (issue #2088).
DELIVERY_LIMIT = timedelta(minutes=30)
#: The note sent back when GitHub cannot rebase the branch commit by commit (issue #4727).
NOT_REBASABLE = (
    "the branch as a whole merges with main, but GitHub cannot rebase it commit by commit: an early "
    "commit conflicts with main and a later one undoes it. Rebase the branch onto main commit by "
    "commit, resolving each commit in turn, or squash its commits into one, then push"
)


@dataclass(frozen=True)
class Review:
    """One review on a pull request, as the gateway reports it."""

    state: str  # ``CHANGES_REQUESTED``, ``APPROVED``, ``COMMENTED``, ...
    submitted_at: str  # ISO 8601, comparable as text when in the same zone
    body: str = ""
    author: str = ""
    review_id: str = ""


@dataclass(frozen=True)
class SentBack:
    """A delivered pull request a person sent back, with the review to answer."""

    pr: str
    review: Review
    event: str = REVIEW_EVENT  # another step (a red CI run, issue #1350) names its own
    heading: str = REVIEW_HEADING
    lead: str = ""  # the line before the text; empty gives the review's own


def changes_requested(
    *,
    draft: bool,
    reviews: Iterable[Review],
    last_push_at: str,
    on_head: bool = False,
    owner: str | None = None,
) -> Review | None:
    """The newest "changes requested" review newer than the last push.

    A review the last push already answered asks for nothing new, so it gives
    None. A ready pull request counts only when ``on_head`` says the caller kept
    the reviews made on its current head: on 18 December PR #1503 (issue #1456)
    was ready, held by its likeness label, with a change request no push had
    answered, and the loop never sent it back (issue #1511). With ``owner``
    named, only that login's review counts; anyone else's never reaches the
    engine (GIT-R28, issue #6803).
    """
    if not draft and not on_head:
        return None
    asked = [review for review in reviews if _asks(review, last_push_at, owner)]
    return max(asked, key=lambda review: review.submitted_at, default=None)


def _asks(review: Review, last_push_at: str, owner: str | None) -> bool:
    """Whether one review asks for changes the last push has not answered, by the owner when named."""
    if owner is not None and review.author != owner:
        return False
    return review.state.upper() == "CHANGES_REQUESTED" and review.submitted_at > last_push_at
