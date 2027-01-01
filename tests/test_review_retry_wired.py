"""The loop `dev-org work` builds carries the sent-back step (issue #1326)."""

from __future__ import annotations

from dev_org.adapters.gateway.github_sent_back import sent_back_source
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.merge.gate.review_retry import REVIEW_HEADING, ReviewRetry
from dev_org.entries.commands import work
from dev_org.model.board.board import BoardIssue

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)
HEAD = "abc123"


class FakeGitHub:
    """Open pull requests and reviews, shaped as the GitHub gateway reports them."""

    def __init__(self, reviews: list[dict[str, object]], *, draft: bool = True) -> None:
        self.reviews = reviews
        self.draft = draft

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": "1245", "branch": "devorg/1239-real-data", "draft": self.draft, "head_sha": HEAD}]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        assert pr == "1245"
        return self.reviews


def _issue() -> BoardIssue:
    return BoardIssue(
        external_id="1239",
        title="the terminal view's real data",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        has_open_pr=True,
        body=BODY,
    )


def _sent_back(commit_id: str = HEAD) -> dict[str, object]:
    return {
        "user": "supervisor",
        "state": "CHANGES_REQUESTED",
        "body": "Show the real numbers, not the demo.",
        "submitted_at": "2026-12-16T22:36:00Z",
        "commit_id": commit_id,
    }


def _picked(github: FakeGitHub) -> list[BoardIssue]:
    delivered: list[BoardIssue] = []

    def deliver(chosen: BoardIssue) -> str:
        delivered.append(chosen)
        return "PR-1245"

    loop = BoardLoop(fetch=lambda: [_issue()], deliver=deliver, on_event=lambda _t, _p: None)
    loop.review_retry = ReviewRetry(source=sent_back_source(lambda: github))
    loop.run_once()
    loop.run_once()
    return delivered


def test_the_work_command_wiring_sets_the_sent_back_step() -> None:
    loop = BoardLoop(fetch=list, deliver=lambda _issue: None)

    work.wire_steps(loop, "owner/repo")

    assert isinstance(loop.review_retry, ReviewRetry)
    assert loop.idle_groom is not None


def test_an_open_pr_sent_back_with_a_newer_review_is_picked_again_with_its_text() -> None:
    delivered = _picked(FakeGitHub([_sent_back()]))

    # once: the same review is not retried twice
    assert [issue.external_id for issue in delivered] == ["1239"]
    assert REVIEW_HEADING in delivered[0].body
    assert "Show the real numbers, not the demo." in delivered[0].body
    assert "PR #1245" in delivered[0].body


def test_a_review_an_earlier_head_received_is_already_answered() -> None:
    assert _picked(FakeGitHub([_sent_back(commit_id="older")])) == []


def test_a_ready_pull_request_with_a_change_request_on_its_head_is_sent_back() -> None:
    """A ready pull request a person asked to change is not finished work (issue #1511)."""
    delivered = _picked(FakeGitHub([_sent_back()], draft=False))
    assert [issue.external_id for issue in delivered] == ["1239"]


def test_a_ready_pull_request_reviewed_on_an_earlier_head_is_not_sent_back() -> None:
    assert _picked(FakeGitHub([_sent_back(commit_id="older")], draft=False)) == []
