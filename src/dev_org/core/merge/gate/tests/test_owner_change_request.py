"""An owner's change request reaches the delivery as words (GIT-R28, issue #6803).

When the operator's login asks for changes on a pull request dev-org opened,
the next look reads the review and starts a new attempt on the same branch,
whose engine gets the review's text as it was written, the way ``dev-org say``
sends words. A change request by any other login starts nothing. These tests
run the whole path through the loop, with a fake GitHub behind the adapter.
"""

from __future__ import annotations

from dev_org.adapters.gateway.github_sent_back import sent_back_source
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.merge.gate.review_retry import REVIEW_EVENT, ReviewRetry
from dev_org.model.board.board import BoardIssue
from dev_org.model.names.branches import branch_for_pick

OWNER = "acme"
BRANCH = "devorg/6801-totals-read-true"
HEAD = "6801cafe"
WORDS = "Keep the currency symbol, and round the totals to whole kroner."
BODY = (
    "Short name: totals read true\n\n## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)


class _Pr:
    """A draft delivery pull request with one change request on its head commit."""

    def __init__(self, reviewer: str) -> None:
        self.reviewer = reviewer

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": "6810", "branch": BRANCH, "draft": True, "head_sha": HEAD, "labels": []}]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        assert pr == "6810"
        review = {"state": "CHANGES_REQUESTED", "body": WORDS, "submitted_at": "2027-01-02T09:00:00Z"}
        return [{**review, "user": self.reviewer, "commit_id": HEAD}]


def _issue() -> BoardIssue:
    return BoardIssue(
        external_id="6801",
        title="the totals read true",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        has_open_pr=True,
        body=BODY,
    )


def _look(reviewer: str) -> tuple[list[BoardIssue], list[str]]:
    """One look of the loop at the pull request; the issues delivered and the events written."""
    delivered: list[BoardIssue] = []
    events: list[str] = []

    def deliver(chosen: BoardIssue) -> str:
        delivered.append(chosen)
        return "PR-6810"

    loop = BoardLoop(fetch=lambda: [_issue()], deliver=deliver, on_event=lambda kind, _p: events.append(kind))
    loop.review_retry = ReviewRetry(source=sent_back_source(lambda: _Pr(reviewer), OWNER))
    loop.run_once()
    return delivered, events


def test_an_owner_change_request_reaches_the_engine_as_words() -> None:
    delivered, events = _look(OWNER)

    assert REVIEW_EVENT in events
    assert [issue.external_id for issue in delivered] == ["6801"]
    words = delivered[0].body.split(f"by {OWNER} with this review:\n\n", 1)[1]
    assert words.strip() == WORDS  # the text goes unchanged, as `dev-org say` sends it


def test_the_new_attempt_keeps_the_branch() -> None:
    delivered, _ = _look(OWNER)

    assert delivered[0].continues_own_pr
    assert branch_for_pick(delivered[0]) == BRANCH


def test_a_change_request_by_someone_else_is_left_alone() -> None:
    delivered, events = _look("passer-by")

    assert delivered == []
    assert REVIEW_EVENT not in events
