"""A conflicted PR handed back and left alone is picked again after the rebase wait (issue #3414)."""

from __future__ import annotations

from datetime import UTC, datetime

from dev_org.core.merge.gate.rebase_wait import REBASE_WAIT, waits_for_rebase
from dev_org.core.merge.gate.review_retry import CONFLICT_EVENT, Review, ReviewRetry, SentBack
from dev_org.core.merge.steps.merge import PullRequest
from dev_org.core.merge.steps.merge.conflict_give_up import last_returned
from dev_org.model.board.board import BoardIssue

KEY = "3359"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _issue(*, ready: bool) -> BoardIssue:
    return BoardIssue(
        external_id=KEY, title="issue 3359", labels=frozenset({"ready"}), has_open_pr=True, has_ready_pr=ready
    )


def _cycle(retry: ReviewRetry, started: set[str], *, ready: bool) -> list[BoardIssue]:
    return retry.reopen([_issue(ready=ready)], started=started, running=(), emit=lambda *_: None)


def _sent(_: BoardIssue) -> SentBack:
    review = Review(state="CONFLICT", submitted_at="head1", review_id="conflict-head1")
    return SentBack(pr="3359", review=review, event=CONFLICT_EVENT)


def _picked_after_wait(*, ready: bool) -> None:
    clock = Clock()
    retry = ReviewRetry(source=_sent, clock=clock)
    started = {KEY}
    assert not _cycle(retry, started, ready=ready)[0].has_open_pr  # first hand-back releases it
    started.add(KEY)  # the loop picked it; the engine pushed nothing
    clock.now += REBASE_WAIT.total_seconds() - 1
    _cycle(retry, started, ready=ready)
    assert KEY in started  # still waits: not 20 minutes yet
    clock.now += 1
    seen = _cycle(retry, started, ready=ready)[0]
    assert KEY not in started  # released for the pick within this cycle
    assert not seen.has_open_pr  # the open PR no longer keeps it out of the pick


def test_idle_conflicted_draft_is_picked_again_after_the_wait() -> None:
    _picked_after_wait(ready=False)


def test_idle_conflicted_ready_pr_is_picked_again_after_the_wait() -> None:
    _picked_after_wait(ready=True)


def test_merge_pass_names_when_the_pr_is_picked() -> None:
    handed = datetime(2026, 12, 23, 13, 2, tzinfo=UTC)
    assert waits_for_rebase(handed) == "waits for a rebase, picked at 13:22 UTC"
    assert "picked within 20 minutes" in waits_for_rebase(None)


def test_merge_pass_reads_the_hand_back_time() -> None:
    pr = PullRequest(number="3359", branch="devorg/3359-x", head_sha="abc")
    returns = {"3359": "abc:1:2026-12-23T13:02:00+00:00"}
    assert last_returned(returns, pr) == datetime(2026, 12, 23, 13, 2, tzinfo=UTC)
