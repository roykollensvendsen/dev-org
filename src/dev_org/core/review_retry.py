"""Retry an issue whose pull request a person sent back with a review (issue #1236).

The board loop never picks an issue twice in one run: once delivered, it
waits for its pull request. On 16 December the supervisor turned PR #1234
(issue #1230) back into a draft with a "changes requested" review, and the
loop skipped issue #1230 every cycle until a person started it by hand. A
pull request sent back is work waiting for the engine, not for the person.

This module holds that one decision. The caller (the CLI) wires a
source callable that reads the delivered pull request through its
gateway; the loop knows only the contract (ADR-DEV-012). When the source
answers with a :class:`SentBack`, the issue leaves the run's started set, the
loop writes ``loop.retry_after_review``, and the issue the engine gets carries
the review's text under :data:`REVIEW_HEADING`, so the retry reads what to fix.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from dev_org.core.board import BoardIssue

#: The heading the review's text is put under in the retry's brief.
REVIEW_HEADING = "## Review to answer"

#: Review states that decide; a plain comment leaves the earlier decision standing.
_DECIDING = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})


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


def changes_requested(*, draft: bool, reviews: Iterable[Review], last_push_at: str) -> Review | None:
    """The newest "changes requested" review newer than the last push, on a draft only.

    A ready pull request is finished work waiting for its merge, and a review
    the last push already answered asks for nothing new, so both give None.
    """
    if not draft:
        return None
    asked = [r for r in reviews if r.state.upper() == "CHANGES_REQUESTED" and r.submitted_at > last_push_at]
    return max(asked, key=lambda review: review.submitted_at, default=None)


def stale_reviewers(reviews: Iterable[Mapping[str, object]], *, head_sha: object) -> tuple[str, ...]:
    """Who still blocks a PR with a "changes requested" review an older commit answered.

    A reviewer counts when their latest deciding review asks for changes on
    a commit other than the head: a push came after it (issue #1333). The
    reviews come in the order GitHub gives, oldest first.
    """
    head = str(head_sha or "")
    latest: dict[str, Mapping[str, object]] = {}
    for review in reviews:
        author = str(review.get("user") or review.get("author") or "")
        if author and str(review.get("state") or "").upper() in _DECIDING:
            latest[author] = review
    return tuple(
        author
        for author, review in latest.items()
        if str(review.get("state") or "").upper() == "CHANGES_REQUESTED"
        and head
        and str(review.get("commit_id") or "") not in {"", head}
    )


def with_review(issue: BoardIssue, sent: SentBack) -> BoardIssue:
    """The issue as the retry gets it: its body plus the review's text.

    The pull request is the issue's own draft, which the delivery continues,
    so it no longer counts as a holder that keeps the issue out of the pick.
    """
    who = f" by {sent.review.author}" if sent.review.author else ""
    note = f"{REVIEW_HEADING}\n\nPR #{sent.pr} was sent back{who} with this review:\n\n{sent.review.body}\n"
    body = f"{issue.body.rstrip()}\n\n{note}"
    return replace(issue, body=body, has_open_pr=False, has_ready_pr=False, has_branch=False)


@dataclass
class ReviewRetry:
    """The loop's sent-back step: reopen a delivered issue a review sent back.

    ``source`` answers, for one delivered issue, its sent-back review or None. ``answered`` remembers each
    review already retried, so a delivery that pushed nothing is not retried
    for the same review again and again.
    """

    source: Callable[[BoardIssue], SentBack | None]
    answered: dict[str, SentBack] = field(default_factory=dict)
    _seen: set[tuple[str, str, str]] = field(default_factory=set)

    def reopen(
        self,
        issues: list[BoardIssue],
        *,
        started: set[str],
        running: Iterable[int],
        emit: Callable[[str, dict[str, object]], None],
    ) -> list[BoardIssue]:
        """Release every delivered issue sent back; return the issues as the loop sees them.

        ``started`` is the loop's set of issues this run started; a sent-back
        issue is removed from it so the selection may pick it again. An issue
        with an open pull request from an earlier run is asked too (issue #1326).
        An issue a lane delivers now (``running``) is never asked about.
        """
        busy = {str(number) for number in running}
        for issue in issues:
            key = issue.external_id
            if (key not in started and not issue.has_open_pr) or key in busy:
                continue
            try:
                sent = self.source(issue)
            except OSError, RuntimeError, ValueError:
                continue  # an unreadable pull request leaves the issue waiting, as before
            if sent is None or (key, sent.pr, _review_key(sent.review)) in self._seen:
                continue
            self._seen.add((key, sent.pr, _review_key(sent.review)))
            self.answered[key] = sent
            started.discard(key)
            emit("loop.retry_after_review", _payload(issue, sent))
        answered = self.answered
        return [with_review(i, answered[i.external_id]) if i.external_id in answered else i for i in issues]


def reopened(
    retry: ReviewRetry | None,
    issues: list[BoardIssue],
    started: set[str],
    running: Iterable[int],
    emit: Callable[[str, dict[str, object]], None],
) -> list[BoardIssue]:
    """The loop's one call: the issues unchanged when no sent-back step is wired."""
    if retry is None:
        return issues
    return retry.reopen(issues, started=started, running=running, emit=emit)


def _review_key(review: Review) -> str:
    return review.review_id or review.submitted_at


def _payload(issue: BoardIssue, sent: SentBack) -> dict[str, object]:
    review = {
        "state": sent.review.state,
        "submitted_at": sent.review.submitted_at,
        "author": sent.review.author,
    }
    if sent.review.review_id:
        review["id"] = sent.review.review_id
    return {"external_id": issue.external_id, "title": issue.title, "pr": sent.pr, "review": review}
