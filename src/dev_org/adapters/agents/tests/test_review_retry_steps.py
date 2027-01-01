"""The rules that release a sent-back issue, each pinned by what it keeps (issue #2586).

An issue whose pull request was sent back is either released, so it can be
picked again, or withheld with a reason a person reads. These pin the reason
of each rule and what the loop remembers after it.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.merge.gate import review_retry
from dev_org.core.merge.gate.review_retry import CONFLICT_EVENT, REVIEW_EVENT, Review, ReviewRetry, SentBack
from dev_org.model.board.board import BoardIssue

KEY = "2586"


def _issue(*, ready: bool) -> BoardIssue:
    return BoardIssue(
        external_id=KEY,
        title="issue 2586",
        labels=frozenset({"ready", "type:delivery"}),
        has_open_pr=True,
        has_ready_pr=ready,
        body="## Why\n\nNeeded.\n",
    )


def _sent(state: str, event: str) -> SentBack:
    return SentBack(pr="77", review=Review(state=state, submitted_at="steps-head"), event=event)


def _look(
    retry: ReviewRetry, *, ready: bool, running: tuple[int, ...] = ()
) -> tuple[BoardIssue, set[str], list[str]]:
    """One look at the issue: how the loop sees it, what stays started, and the events."""
    started = {KEY}
    events: list[str] = []
    seen = retry.reopen(
        [_issue(ready=ready)], started=started, running=running, emit=lambda kind, _: events.append(kind)
    )
    return seen[0], started, events


def test_each_reason_to_withhold_an_issue_is_kept() -> None:
    """A ready pull request, a conflict already tried and a review already sent back."""
    commented = ReviewRetry(source=lambda _: _sent("COMMENTED", "review.commented"))
    assert _look(commented, ready=True)[1:] == ({KEY}, [])
    assert commented.withheld == {KEY: "PR #77 is ready, so its commented send-back waits for a person"}

    conflict = ReviewRetry(source=lambda _: _sent("CONFLICT", CONFLICT_EVENT))
    assert _look(conflict, ready=True)[1:] == (set(), [CONFLICT_EVENT])
    assert conflict.withheld == {}
    assert _look(conflict, ready=True)[1:] == ({KEY}, [])
    assert conflict.withheld == {KEY: "PR #77 is ready and its conflict was already tried; it awaits a push"}

    review = ReviewRetry(source=lambda _: _sent("CHANGES_REQUESTED", REVIEW_EVENT))
    assert _look(review, ready=False)[1:] == (set(), [REVIEW_EVENT])
    assert review.withheld == {}
    assert _look(review, ready=False)[1:] == ({KEY}, [])
    assert review.withheld == {KEY: "PR #77's review was already sent back; it awaits a push"}


def test_a_ready_pull_request_nobody_sent_back_waits_and_drops_its_old_release() -> None:
    """No reason is given, and a release from while it was a draft is forgotten."""
    answers = [_sent("CHANGES_REQUESTED", REVIEW_EVENT), None]
    retry = ReviewRetry(source=lambda _: answers.pop(0))
    assert not _look(retry, ready=False)[0].has_open_pr

    seen, started, events = _look(retry, ready=True)

    assert (seen, started, events) == (_issue(ready=True), {KEY}, [])
    assert retry.answered == {}
    assert retry.withheld == {}


def test_an_issue_being_delivered_now_is_never_asked_about() -> None:
    """A running lane owns the issue, so its pull request is not read."""
    asked: list[str] = []
    retry = ReviewRetry(source=lambda issue: asked.append(issue.external_id))

    assert _look(retry, ready=False, running=(int(KEY),))[1:] == ({KEY}, [])
    assert asked == []


def test_no_function_that_releases_a_sent_back_issue_is_over_ten() -> None:
    """Each rule is a small step, so none hides among the others (issue #2586)."""
    source = pathlib.Path(review_retry.__file__).read_text(encoding="utf-8")
    functions = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)]
    assert "reopen" in {node.name for node in functions}
    over = [(node.name, complexity(node)) for node in functions if complexity(node) > 10]
    assert over == []
