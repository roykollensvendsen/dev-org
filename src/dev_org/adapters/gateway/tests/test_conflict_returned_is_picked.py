"""A pull request the merge pass sends back for its conflict is picked again (issue #5351).

On 28 December at 03.27 UTC the merge pass sent ready PR #5349 (issue #5307)
back to its engine with two conflicting hunks. Every look after that skipped
issue #5307 for having an open pull request, until a person rebased it by hand.
"""

from __future__ import annotations

from dev_org.adapters.gateway.github_sent_back import conflict_note, sent_back_source
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.merge.gate.review_retry import CONFLICT_EVENT, RETURNED_EVENT, ReviewRetry, noting_returns
from dev_org.model.board.board import BoardIssue

HEAD = "d84125d"
BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)


class FakeGitHub:
    """One open, ready delivery pull request with the merge pass's conflict comment on its head."""

    def __init__(self) -> None:
        self.comments = [conflict_note(HEAD, ["src/x.py: two sides each add one name"])]

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": "5349", "branch": "devorg/5307-the-parser", "draft": False, "head_sha": HEAD}]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        assert pr == "5349"
        return []

    def issue_comments(self, external_id: str) -> list[str]:
        assert external_id == "5349"
        return list(self.comments)


def _issue() -> BoardIssue:
    return BoardIssue(
        external_id="5307",
        title="The issue parser leaves the demo check to its caller",
        labels=frozenset({"ready", "type:delivery", "prio:1"}),
        has_open_pr=True,
        has_ready_pr=True,
        body=BODY,
    )


def _retry() -> ReviewRetry:
    """The sent-back step with this head already counted as tried, as on 28 December."""
    tried = {("5307", "5349", f"conflict-{HEAD}")}
    return ReviewRetry(source=sent_back_source(FakeGitHub), conflicts_tried=tried)


def _return_conflict(retry: ReviewRetry) -> None:
    """The merge pass's record, through the sink the wiring wraps around it."""
    sink = noting_returns(lambda _t, _p: None, retry.returned)
    sink(RETURNED_EVENT, {"pr": "5349", "step": "engine", "hunks": ["src/x.py"]})


def test_one_look_after_the_return_picks_the_issue_on_its_own_branch() -> None:
    delivered: list[BoardIssue] = []
    events: list[str] = []

    def deliver(chosen: BoardIssue) -> dict[str, object]:
        delivered.append(chosen)
        return {"pr": "5349", "draft": False}

    loop = BoardLoop(
        fetch=lambda: [_issue()], deliver=deliver, on_event=lambda event, _payload: events.append(event)
    )
    loop.review_retry = _retry()
    _return_conflict(loop.review_retry)

    loop.run_once()

    assert [issue.external_id for issue in delivered] == ["5307"]
    assert delivered[0].continues_own_pr  # the rebase keeps the pull request's own branch
    assert CONFLICT_EVENT in events


def test_without_the_return_the_look_skips_the_issue_as_before() -> None:
    delivered: list[BoardIssue] = []
    loop = BoardLoop(fetch=lambda: [_issue()], deliver=delivered.append, on_event=lambda _e, _p: None)
    loop.review_retry = _retry()

    loop.run_once()

    assert delivered == []


def test_a_rebased_pr_is_ready_again_and_a_second_return_on_its_head_waits() -> None:
    retry = _retry()
    events: list[str] = []
    started = {"5307"}
    _return_conflict(retry)

    released = retry.reopen([_issue()], started=started, running=(), emit=lambda e, _p: events.append(e))
    assert released[0].continues_own_pr
    assert not released[0].has_open_pr  # the open PR no longer keeps it out of the pick

    # The rebase pushed and ended on the ready pull request, which the merge pass arms again.
    retry.spend({"pr": "5349", "draft": False}, "5307", started)
    assert "5307" in started
    assert "5307" not in retry.answered

    # The same head conflicts again: no second release, so the merge pass's give-up takes it.
    _return_conflict(retry)
    again = retry.reopen([_issue()], started=started, running=(), emit=lambda e, _p: events.append(e))

    assert events == [CONFLICT_EVENT]
    assert "5307" in started
    assert again[0].has_open_pr
    assert "awaits a push" in retry.withheld["5307"]
