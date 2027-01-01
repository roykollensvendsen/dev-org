"""A pull request sent back with a review is retried in the same run (issue #1236)."""

from __future__ import annotations

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.merge.gate.review_retry import (
    REVIEW_HEADING,
    Review,
    ReviewRetry,
    SentBack,
    changes_requested,
)
from dev_org.model.board.board import BoardIssue

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)
PUSHED = "2026-12-16T20:40:00Z"
SENT_BACK = Review(
    state="CHANGES_REQUESTED",
    submitted_at="2026-12-16T20:55:00Z",
    body="The screenshots do not look like the demo.",
    author="supervisor",
    review_id="r1",
)


def _issue(*, has_open_pr: bool = False) -> BoardIssue:
    return BoardIssue(
        external_id="1230",
        title="issue 1230",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        has_open_pr=has_open_pr,
        body=BODY,
    )


def _run(
    *, draft: bool, reviews: list[Review]
) -> tuple[list[BoardIssue], list[tuple[str, dict[str, object]]]]:
    """Deliver issue #1230 once, then look again with its PR in the given state."""
    delivered: list[BoardIssue] = []
    events: list[tuple[str, dict[str, object]]] = []
    board = [_issue()]

    def deliver(chosen: BoardIssue) -> object:
        delivered.append(chosen)
        board[0] = _issue(has_open_pr=True)
        return {"pr": "1234", "draft": draft}

    def source(_issue: BoardIssue) -> SentBack | None:
        review = changes_requested(draft=draft, reviews=reviews, last_push_at=PUSHED)
        return None if review is None else SentBack(pr="1234", review=review)

    loop = BoardLoop(fetch=lambda: list(board), deliver=deliver, on_event=lambda t, p: events.append((t, p)))
    loop.review_retry = ReviewRetry(source=source)
    loop.run_once()
    loop.run_once()
    loop.run_once()
    return delivered, events


def test_a_draft_sent_back_with_a_review_is_picked_again_and_written_on_the_trail() -> None:
    delivered, events = _run(draft=True, reviews=[SENT_BACK])

    assert [issue.external_id for issue in delivered] == ["1230", "1230"]
    retries = [payload for kind, payload in events if kind == "loop.retry_after_review"]
    assert len(retries) == 1  # the same review is answered once, not every look
    assert retries[0]["external_id"] == "1230"
    assert retries[0]["pr"] == "1234"
    assert retries[0]["review"] == {
        "state": "CHANGES_REQUESTED",
        "submitted_at": SENT_BACK.submitted_at,
        "author": "supervisor",
        "id": "r1",
    }


def test_the_retry_brief_carries_the_review_text() -> None:
    delivered, _ = _run(draft=True, reviews=[SENT_BACK])

    retry = delivered[1]
    assert REVIEW_HEADING in retry.body
    assert "The screenshots do not look like the demo." in retry.body
    assert "PR #1234" in retry.body
    assert "## Expected files" in retry.body


def test_a_ready_pull_request_with_no_such_review_still_waits() -> None:
    approved = Review(state="APPROVED", submitted_at="2026-12-16T20:55:00Z")
    delivered, events = _run(draft=False, reviews=[approved])

    assert [issue.external_id for issue in delivered] == ["1230"]
    assert not [kind for kind, _ in events if kind == "loop.retry_after_review"]
    waits = [p["reason"] for kind, p in events if kind == "loop.skipped" and p["external_id"] == "1230"]
    assert "already delivered in this run; it waits for its open PR #1234" in waits


def test_a_review_the_last_push_already_answered_asks_for_nothing() -> None:
    old = Review(state="CHANGES_REQUESTED", submitted_at="2026-12-16T20:00:00Z")

    assert changes_requested(draft=True, reviews=[old], last_push_at=PUSHED) is None
    assert changes_requested(draft=False, reviews=[SENT_BACK], last_push_at=PUSHED) is None
    assert changes_requested(draft=True, reviews=[old, SENT_BACK], last_push_at=PUSHED) == SENT_BACK
