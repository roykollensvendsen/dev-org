"""A change request on a ready pull request reaches its engine (issue #1511).

On 18 December the supervisor asked for changes on PR #1503 (issue #1456),
which was ready and held only by its missing likeness label. The loop kept
skipping issue #1456 with "it already has an open PR" and never sent the
review back. These tests replay that state through a fake gateway.
"""

from __future__ import annotations

from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.review_retry import REVIEW_HEADING, ReviewRetry
from dev_org.gateway.github_sent_back import CONFLICT_MARK, sent_back_source

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)
HEAD = "1503beef"
REVIEW_TEXT = "The CI bars sit near 0 minutes, and the merged counts overwrite the legend."


class Pr1503:
    """PR #1503 as GitHub showed it: open, ready, no likeness label, a change request on its head."""

    def __init__(self, *, reviews: list[dict[str, object]], comments: list[str] | None = None) -> None:
        self.reviews = reviews
        self.comments = comments or []

    def list_open_prs(self) -> list[dict[str, object]]:
        branch = "devorg/1456-time-in-checks-chart"
        return [{"number": "1503", "branch": branch, "draft": False, "head_sha": HEAD, "labels": []}]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        assert pr == "1503"
        return self.reviews

    def issue_comments(self, external_id: str) -> list[str]:
        assert external_id == "1503"
        return self.comments


def _issue() -> BoardIssue:
    return BoardIssue(
        external_id="1456",
        title="the time charts read true",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        has_open_pr=True,
        has_ready_pr=True,
        body=BODY,
    )


def _change_request(commit_id: str = HEAD) -> dict[str, object]:
    return {
        "user": "supervisor",
        "state": "CHANGES_REQUESTED",
        "body": REVIEW_TEXT,
        "submitted_at": "2026-12-18T04:24:00Z",
        "commit_id": commit_id,
    }


def _run(github: Pr1503, cycles: int = 2) -> tuple[list[BoardIssue], list[tuple[str, dict[str, object]]]]:
    delivered: list[BoardIssue] = []
    events: list[tuple[str, dict[str, object]]] = []

    def deliver(chosen: BoardIssue) -> str:
        delivered.append(chosen)
        return "PR-1503"

    loop = BoardLoop(fetch=lambda: [_issue()], deliver=deliver, on_event=lambda t, p: events.append((t, p)))
    loop.review_retry = ReviewRetry(source=sent_back_source(lambda: github))
    for _ in range(cycles):
        loop.run_once()
    return delivered, events


def test_a_change_request_on_ready_pr_1503_goes_back_to_its_engine() -> None:
    delivered, events = _run(Pr1503(reviews=[_change_request()]))

    sent = [p for t, p in events if t == "loop.retry_after_review"]
    assert [p["external_id"] for p in sent] == ["1456"]
    assert sent[0]["pr"] == "1503"
    assert [issue.external_id for issue in delivered] == ["1456"]
    assert REVIEW_HEADING in delivered[0].body
    assert REVIEW_TEXT in delivered[0].body


def test_a_change_request_an_earlier_head_received_stays_answered() -> None:
    delivered, events = _run(Pr1503(reviews=[_change_request(commit_id="older")]))

    assert delivered == []
    assert not [t for t, _ in events if t == "loop.retry_after_review"]


def test_a_withheld_send_back_names_the_pr_and_why() -> None:
    conflict = [f"{CONFLICT_MARK}{HEAD} -->\nThis PR conflicts with main."]
    delivered, events = _run(Pr1503(reviews=[], comments=conflict), cycles=1)

    assert delivered == []
    reasons = [p["reason"] for t, p in events if t == "loop.skipped" and p["external_id"] == "1456"]
    assert reasons
    assert all("PR #1503" in str(reason) for reason in reasons)
    assert all(reason != "it already has an open PR" for reason in reasons)
    assert any("is ready" in str(reason) for reason in reasons)


def test_a_change_request_already_sent_back_names_the_wait_for_the_push() -> None:
    retry = ReviewRetry(source=sent_back_source(lambda: Pr1503(reviews=[_change_request()])))
    started: set[str] = set()
    retry.reopen([_issue()], started=started, running=(), emit=lambda *_: None)
    retry.reopen([_issue()], started=started, running=(), emit=lambda *_: None)

    assert "PR #1503" in retry.withheld["1456"]
    assert "push" in retry.withheld["1456"]
