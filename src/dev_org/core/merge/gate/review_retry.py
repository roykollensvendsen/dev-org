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

import time
from contextlib import suppress
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from dev_org.core.merge.drafts.ready_pr_guard import (
    READY_RELEASES,
    conflict_already_tried,
    drop_held_releases,
    holds_ready_pr,
    ready_withheld,
    spend_releases,
)
from dev_org.core.merge.gate.rebase_wait import rebase_due
from dev_org.model.results.burst_limit import MIN_WAIT, burst_wait, refusal, refused
from dev_org.model.results.sent_back import (
    CONFLICT_EVENT,
    REVIEW_EVENT,
    REVIEW_HEADING,
    Review,
    SentBack,
    changes_requested,
)
from dev_org.model.slices.released_split import for_rework

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from dev_org.model.board.board import BoardIssue

#: The event written once when an issue's open pull request stays unreadable (issue #1593).
UNREADABLE_EVENT = "delivery.pr_unreadable"
#: How many looks in a row a pull request may be unreadable before a person is told.
UNREADABLE_LOOKS = 3
#: The event written when GitHub's burst limit refuses a read and the loop waits (issue #1715).
LIMITED_EVENT = "delivery.pr_read_limited"
#: The event written when the loop takes off a ``needs:human`` it set for an unreadable PR.
RELEASED_EVENT = "delivery.pr_readable_again"
#: The longest back-off between reads GitHub keeps refusing, in seconds (issue #1822).
MAX_WAIT = 900.0
#: The merge pass's event when it sends a conflicted pull request back to its engine (issue #5351).
RETURNED_EVENT = "merge.conflict_returned"
#: The pull requests the merge pass sent back for a conflict and no look has released yet.
CONFLICTS_RETURNED: set[str] = set()


def noting_returns(
    sink: Callable[[str, dict[str, object]], None], returned: set[str] = CONFLICTS_RETURNED
) -> Callable[[str, dict[str, object]], None]:
    """The merge pass's sink, noting each pull request it sends back for a conflict (issue #5351).

    On 28 December PR #5349 was sent back at 03.27 UTC and no look picked issue
    #5307 again for over an hour. The note lets the next read release it at once.
    """

    def note(event_type: str, payload: dict[str, object]) -> None:
        if event_type == RETURNED_EVENT and payload.get("pr"):
            returned.add(str(payload["pr"]))
        sink(event_type, payload)

    return note


def with_review(issue: BoardIssue, sent: SentBack) -> BoardIssue:
    """The issue as the retry gets it: its body plus the review's text.

    The pull request is the issue's own draft, which the delivery continues,
    so it no longer counts as a holder that keeps the issue out of the pick.
    Its files are already its own, so another issue's PR on them never holds it either (issue #3569).
    """
    who = f" by {sent.review.author}" if sent.review.author else ""
    lead = sent.lead or f"PR #{sent.pr} was sent back{who} with this review:"
    note = f"{sent.heading}\n\n{lead}\n\n{sent.review.body}\n"
    body = f"{issue.body.rstrip()}\n\n{note}"
    reworked = for_rework(issue)  # a split holds only a fresh delivery (issue #3541)
    freed = replace(reworked, has_open_pr=False, has_ready_pr=False, has_branch=False)
    return replace(freed, body=body, continues_own_pr=True)


#: The heading over the kept work and the review's findings in a going-on attempt's issue (issue #5332).
KEPT_WORK_HEADING = "## Kept work from the last attempt"


def with_kept_work(issue: BoardIssue, tag: str, findings: str) -> BoardIssue:
    """The issue as its next attempt gets it after a release that went on (issue #5332).

    The body ends on the saved ``partial/`` tag to start from and the review's
    findings, so the attempt fixes the named failures instead of starting over.
    """
    start = f"Start from the saved work under the tag `{tag}`; fetch it with `git fetch origin tag {tag}`."
    note = f"{KEPT_WORK_HEADING}\n\n{start}\n\nThe pull request review found:\n\n{findings.strip()}\n"
    return replace(issue, body=f"{issue.body.rstrip()}\n\n{note}")


@dataclass
class ReviewRetry:
    """The loop's sent-back step: reopen a delivered issue a review sent back.

    ``source`` answers, for one delivered issue, its sent-back review or None. ``answered`` remembers each
    review already retried, so a delivery that pushed nothing is not retried
    for the same review again and again.
    """

    source: Callable[[BoardIssue], SentBack | None]
    answered: dict[str, SentBack] = field(default_factory=dict)
    #: Why an issue with an open pull request was not sent back on the last look (issue #1511).
    withheld: dict[str, str] = field(default_factory=dict)
    #: Told ``(issue, comment)`` to put an issue in Needs you when its PR stays unreadable.
    hold: Callable[[str, str], None] | None = None
    #: How many looks in a row each issue's open pull request could not be read.
    unreadable: dict[str, int] = field(default_factory=dict)
    #: When, on ``clock``, each issue GitHub's burst limit refused may be read again (issue #1715).
    waiting: dict[str, float] = field(default_factory=dict)
    clock: Callable[[], float] = time.monotonic
    #: Told ``issue`` to take off the ``needs:human`` this step set, once its PR reads or closes.
    release: Callable[[str], None] | None = None
    #: The issues this step put in Needs you for an unreadable PR (issue #1822).
    held: set[str] = field(default_factory=set)
    #: How many refusals (403 or 429) in a row each issue's PR read met, for the back-off.
    refusals: dict[str, int] = field(default_factory=dict)
    #: Each ready PR's conflict head already handed to the engine (issue #1770).
    conflicts_tried: set[tuple[str, str, str]] = field(default_factory=set)
    #: When, on ``clock``, each send-back was last released, for the rebase wait (issue #3414).
    handed: dict[tuple[str, str, str], float] = field(default_factory=dict)
    #: The pull requests the merge pass sent back for a conflict since a look last read them (issue #5351).
    returned: set[str] = field(default_factory=set)
    _seen: set[tuple[str, str, str]] = field(default_factory=set)

    def _read(
        self, issue: BoardIssue, emit: Callable[[str, dict[str, object]], None]
    ) -> tuple[bool, SentBack | None]:
        """Ask the source about one issue; False when it could not be read this look.

        A burst refusal (a 403 or 429 with GitHub's secondary-limit signs) is a wait:
        the issue is not read again until GitHub's ``retry-after`` (at least 60 s) has
        passed, and it never counts toward :data:`UNREADABLE_LOOKS` (issue #1715). Any
        other 403 or 429 is a wait too, doubling up to :data:`MAX_WAIT` (issue #1822).
        """
        key = issue.external_id
        until = self.waiting.get(key)
        if until is not None and self.clock() < until:
            self.withheld[key] = "GitHub's burst limit asked the loop to wait before reading its PR again"
            return False, None
        self.waiting.pop(key, None)
        try:
            sent = self.source(issue)
        except (OSError, RuntimeError, ValueError) as error:
            if burst_wait(error) is None and not refused(error):
                self._unreadable(issue, error, emit)
            else:
                self._refused(issue, error, emit)
            return False, None
        self.refusals.pop(key, None)
        return True, sent

    def _refused(
        self, issue: BoardIssue, error: Exception, emit: Callable[[str, dict[str, object]], None]
    ) -> None:
        """Wait with back-off after GitHub refused the read; a person is never asked (issue #1822)."""
        key = issue.external_id
        count = self.refusals.get(key, 0) + 1
        self.refusals[key] = count
        asked = burst_wait(error)
        # GitHub's own wait is kept; a refusal without one doubles up to the cap.
        wait = asked if asked is not None else min(MAX_WAIT, MIN_WAIT * 2 ** (count - 1))
        self.waiting[key] = self.clock() + wait
        self.withheld[key] = f"GitHub's burst limit refused the read of its PR; it waits {wait:.0f} s"
        facts = {"external_id": key, "title": issue.title, **refusal(error)}
        emit(LIMITED_EVENT, {**facts, "wait": wait, "error": str(error)})
        if asked is None and count == UNREADABLE_LOOKS:
            # A refusal without GitHub's limit signs is named once, but it only waits.
            emit(UNREADABLE_EVENT, {**facts, "error": f"{type(error).__name__}: {error}", "looks": count})

    def _released(self, key: str, emit: Callable[[str, dict[str, object]], None]) -> None:
        """Take off the ``needs:human`` this step set, now its PR reads or has closed."""
        if key not in self.held:
            return
        self.held.discard(key)
        if self.release is not None:
            with suppress(OSError, RuntimeError, ValueError):
                self.release(key)
        emit(RELEASED_EVENT, {"external_id": key})

    def _unreadable(
        self, issue: BoardIssue, error: Exception, emit: Callable[[str, dict[str, object]], None]
    ) -> None:
        """Name the reader's error, and tell a person once after :data:`UNREADABLE_LOOKS` looks.

        On 18 December all 47 looks at issue #1566 said only that PR #1573 "could not
        be read", while ``gh pr view`` read it fine (issue #1593).
        """
        key = issue.external_id
        why = f"{type(error).__name__}: {error}"
        self.withheld[key] = f"its open PR could not be read ({why}), so no review on it is sent back"
        looks = self.unreadable.get(key, 0) + 1
        self.unreadable[key] = looks
        if looks != UNREADABLE_LOOKS:
            return
        facts = {"external_id": key, "title": issue.title, **refusal(error)}
        emit(UNREADABLE_EVENT, {**facts, "error": why, "looks": looks})
        if self.hold is not None:
            note = f"The loop could not read this issue's open pull request on {looks} looks in a row: {why}"
            # A failed hold is quiet: the event above already names the error.
            with suppress(OSError, RuntimeError, ValueError):
                self.hold(key, note)
                self.held.add(key)

    def spend(self, result: object, key: str, started: set[str]) -> None:
        """Use up ``key``'s release once its delivery ended on a ready pull request (issue #4067)."""
        spend_releases(result, key, started, self.answered)

    def drop_held(self, held: Iterable[str]) -> None:
        """Drop the release of every issue a live session holds (issue #4067)."""
        drop_held_releases(held, self.answered)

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
            self.withheld.pop(key, None)
            if (key not in started and not issue.has_open_pr) or key in busy:
                self._forget(issue, emit)
            else:
                self._look(issue, started, emit)
        return self.as_answered(issues)

    def as_answered(self, issues: list[BoardIssue]) -> list[BoardIssue]:
        """The issues with each remembered send-back's text; it asks GitHub nothing (issue #2542)."""
        sent = [(issue, self.answered.get(issue.external_id)) for issue in issues]
        return [issue if back is None else with_review(issue, back) for issue, back in sent]

    def _look(
        self, issue: BoardIssue, started: set[str], emit: Callable[[str, dict[str, object]], None]
    ) -> None:
        """Read one issue's pull request, and release the issue when it was sent back."""
        read, sent = self._read(issue, emit)
        if not read:
            return  # an unreadable or rate-limited pull request leaves the issue waiting
        self.unreadable.pop(issue.external_id, None)
        self._released(issue.external_id, emit)
        if sent is None:
            holds_ready_pr(issue, self.answered)
        elif self._releases(issue, sent, started):
            self._send_back(issue, sent, started, emit)

    def _releases(self, issue: BoardIssue, sent: SentBack, started: set[str]) -> bool:
        """Whether this send-back releases the issue at this look; a fresh conflict return always does."""
        if self._just_returned(issue.external_id, sent):
            return True
        return not self._awaits_pick(issue, sent, started) and self._may_go_back(issue, sent)

    def _forget(self, issue: BoardIssue, emit: Callable[[str, dict[str, object]], None]) -> None:
        """Drop the failed reads of an issue that has no pull request to ask about now."""
        key = issue.external_id
        self.unreadable.pop(key, None)
        self.refusals.pop(key, None)
        self._released(key, emit)  # a closed PR leaves nothing for a person (issue #1822)
        holds_ready_pr(issue, self.answered)

    def _just_returned(self, key: str, sent: SentBack) -> bool:
        """Whether the merge pass just sent this conflict back, on a head never released before (issue #5351).

        Such a send-back releases the issue for a rebase on its own branch
        without the ready-PR waits. A second return on the same head was
        already released once, so it takes the usual path and waits for a push.
        """
        if sent.event != CONFLICT_EVENT or sent.pr not in self.returned:
            return False
        self.returned.discard(sent.pr)
        if _seen_key(key, sent) in self._seen:
            return False
        _conflict_tried(self.conflicts_tried, key, sent)  # notes the head as tried, so it goes back once
        return True

    def _awaits_pick(self, issue: BoardIssue, sent: SentBack, started: set[str]) -> bool:
        """Whether this same conflict already released the issue and no lane has picked it yet.

        On 22 December issue #2854 was released for PR #2868's conflict while another
        delivery held its files. The next read took the release back as "already tried",
        though nothing had tried it, so it was never picked (issue #2889). A release now
        stands until the pick, which puts the issue in ``started``.
        """
        key = issue.external_id
        released = self.answered.get(key)
        if released is None or key in started or not _ready_conflict(issue, sent):
            return False
        return _seen_key(key, released) == _seen_key(key, sent)

    def _may_go_back(self, issue: BoardIssue, sent: SentBack) -> bool:
        """Whether this send-back releases the issue; when not, the reason is kept in ``withheld``."""
        key = issue.external_id
        why = self._ready_pr_waits(key, sent) if issue.has_ready_pr else None
        if why is not None:
            holds_ready_pr(issue, self.answered)
        elif self._awaits_push(issue, sent):
            why = f"PR #{sent.pr}'s review was already sent back; it awaits a push"
        if why is None:
            return True
        self.withheld[key] = why
        return False

    def _awaits_push(self, issue: BoardIssue, sent: SentBack) -> bool:
        """Whether this send-back was already released and is not yet due again.

        A conflict send-back with no new commit is due again after the shared
        rebase wait, so the loop picks its issue to rebase (issue #3414).
        """
        seen = _seen_key(issue.external_id, sent)
        if seen not in self._seen or _ready_conflict(issue, sent):
            return False
        return not self._rebase_due(issue.external_id, sent)

    def _rebase_due(self, key: str, sent: SentBack) -> bool:
        """Whether a conflict send-back released earlier, with no new commit since, is due again."""
        handed = self.handed.get(_seen_key(key, sent))
        return sent.event == CONFLICT_EVENT and handed is not None and rebase_due(handed, self.clock())

    def _ready_pr_waits(self, key: str, sent: SentBack) -> str | None:
        """Why a send-back leaves a ready pull request waiting, or None when it releases it.

        Asking about a conflict records it as tried, so its head is released only once.
        """
        if sent.event not in READY_RELEASES:
            return ready_withheld(sent.pr, sent.review.state)
        if _conflict_tried(self.conflicts_tried, key, sent) and not self._rebase_due(key, sent):
            return f"PR #{sent.pr} is ready and its conflict was already tried; it awaits a push"
        return None

    def _send_back(
        self,
        issue: BoardIssue,
        sent: SentBack,
        started: set[str],
        emit: Callable[[str, dict[str, object]], None],
    ) -> None:
        """Release the issue so it may be picked again, and remember the review as answered."""
        key = issue.external_id
        self._seen.add(_seen_key(key, sent))
        self.handed[_seen_key(key, sent)] = self.clock()
        self.answered[key] = sent
        started.discard(key)
        emit(sent.event, _payload(issue, sent))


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


def skipped_payload(retry: ReviewRetry | None, issue: BoardIssue, reasons: list[str]) -> dict[str, object]:
    """The loop's ``loop.skipped`` payload, naming a withheld send-back before the first reason.

    On 18 December the loop said only "it already has an open PR" for issue
    #1456 while PR #1503's change request never reached the engine (issue #1511).
    """
    withheld = None if retry is None else retry.withheld.get(issue.external_id)
    return {"external_id": issue.external_id, "title": issue.title, "reason": withheld or reasons[0]}


def _ready_conflict(issue: BoardIssue, sent: SentBack) -> bool:
    """Whether a ready PR's conflict was sent back; :func:`_conflict_tried` alone limits its retries.

    It lets a head go again after a delivery's time limit (issue #2088), which the
    record of answered reviews would otherwise refuse for the rest of the run.
    """
    return issue.has_ready_pr and sent.event == CONFLICT_EVENT


def _conflict_tried(tried: set[tuple[str, str, str]], key: str, sent: SentBack) -> bool:
    """Whether a ready PR's conflict send-back was already released once at its head."""
    if sent.event != CONFLICT_EVENT:
        return False
    return conflict_already_tried(tried, issue=key, pr=sent.pr, head=_review_key(sent.review))


def _review_key(review: Review) -> str:
    return review.review_id or review.submitted_at


def _seen_key(key: str, sent: SentBack) -> tuple[str, str, str]:
    """What makes a review the same one as before: its issue, its pull request and itself."""
    return key, sent.pr, _review_key(sent.review)


def _payload(issue: BoardIssue, sent: SentBack) -> dict[str, object]:
    review = {
        "state": sent.review.state,
        "submitted_at": sent.review.submitted_at,
        "author": sent.review.author,
    }
    if sent.review.review_id:
        review["id"] = sent.review.review_id
    return {"external_id": issue.external_id, "title": issue.title, "pr": sent.pr, "review": review}


#: The names other modules take from here; the value types now live in the core's common layer.
__all__ = [
    "CONFLICTS_RETURNED",
    "CONFLICT_EVENT",
    "LIMITED_EVENT",
    "MAX_WAIT",
    "READY_RELEASES",
    "RELEASED_EVENT",
    "RETURNED_EVENT",
    "REVIEW_EVENT",
    "REVIEW_HEADING",
    "UNREADABLE_EVENT",
    "UNREADABLE_LOOKS",
    "Review",
    "ReviewRetry",
    "SentBack",
    "changes_requested",
    "noting_returns",
    "reopened",
    "skipped_payload",
    "with_kept_work",
    "with_review",
]
