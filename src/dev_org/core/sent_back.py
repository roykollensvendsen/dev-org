"""A pull request sent back to the engine, and the review it answers (issue #1975).

These value types sit in core-common so a gateway adapter can build them
without importing the review retry's rules, which rank above the gateway
(ADR-DEV-012). ``core.review_retry`` re-exports them for its callers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The heading the review's text is put under in the retry's brief.
REVIEW_HEADING = "## Review to answer"
#: The event a person's change request writes when it goes back to the engine.
REVIEW_EVENT = "loop.retry_after_review"
#: The event a conflict with main writes when it goes back to the engine.
CONFLICT_EVENT = "loop.retry_after_conflict"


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
    *, draft: bool, reviews: Iterable[Review], last_push_at: str, on_head: bool = False
) -> Review | None:
    """The newest "changes requested" review newer than the last push.

    A review the last push already answered asks for nothing new, so it gives
    None. A ready pull request counts only when ``on_head`` says the caller kept
    the reviews made on its current head: on 18 December PR #1503 (issue #1456)
    was ready, held by its likeness label, with a change request no push had
    answered, and the loop never sent it back (issue #1511).
    """
    if not draft and not on_head:
        return None
    asked = [r for r in reviews if r.state.upper() == "CHANGES_REQUESTED" and r.submitted_at > last_push_at]
    return max(asked, key=lambda review: review.submitted_at, default=None)
