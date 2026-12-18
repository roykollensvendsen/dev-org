"""An issue whose ready pull request is open is never picked again (issue #1116).

On 16 December issue #1110 had its ready PR #1112 open, yet a fresh loop
picked it: another candidate shared a file with it, and the interference gate
routed the work to the "holder" because it had an open PR, as if that PR were
a draft to continue. The delivery then kept the branch's work aside and
restarted it from main. A ready PR now never makes its issue a holder to
advance, and a delivery stops before it restarts a branch a ready PR holds.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

import pytest
from tests.test_board_loop import issue
from tests.test_delivery import (
    FakeBoard,
    FakeGateway,
    FakeGit,
    StartsFromFreshMainEngine,
    _conflicted_branch_repo,
    _git_out,
)

from dev_org.core.board import BoardIssue, pick, pr_claims
from dev_org.core.board_loop import BoardLoop
from dev_org.core.delivery import DeliveryError, DeliveryRunner
from dev_org.core.ready_pr_guard import (
    READY_PR_HOLDS_BRANCH,
    holds_ready_pr,
    ready_pr_on_branch,
    ready_withheld,
)
from dev_org.core.review_retry import Review, ReviewRetry, SentBack
from dev_org.gateway.github_sent_back import CONFLICT_MARK, sent_back_source

if TYPE_CHECKING:
    import pathlib


def _branch_issue(branch: str) -> str:
    return branch.removeprefix("devorg/").split("-", 1)[0] if branch.startswith("devorg/") else ""


#: PR #1112 as GitHub listed it: ready, on the delivery branch, closing #1110.
_READY_PR = {
    "number": 1112,
    "headRefName": "devorg/1110-a-fetch-that-loses-a-ref-lock",
    "body": "Fixes the fetch.\n\nCloses #1110",
    "isDraft": False,
    "labels": [],
}


def _board(holder_body: str) -> list[BoardIssue]:
    """Issue #1110 held by its ready PR, and a candidate sharing its file."""
    held, ready = pr_claims([_READY_PR], branch_issue=_branch_issue)
    shared = issue("1109", body="- src/dev_org/core/fetch_retry.py\n")
    holder = dataclasses.replace(
        issue("1110", body=holder_body), has_open_pr="1110" in held, has_ready_pr="1110" in ready
    )
    return [shared, holder]


def test_a_ready_pr_claims_its_issue_by_branch_and_body() -> None:
    """The board read marks the issue both held and held by a ready PR."""
    held, ready = pr_claims([_READY_PR], branch_issue=_branch_issue)
    assert held == {"1110"}
    assert ready == {"1110"}
    draft = {**_READY_PR, "isDraft": True}
    assert pr_claims([draft], branch_issue=_branch_issue)[1] == frozenset()


def test_a_ready_pr_holder_is_never_advanced() -> None:
    """The overlap gate reports the hold and never routes to a ready PR's issue."""
    board = _board("- src/dev_org/core/fetch_retry.py\n")
    skips: list[tuple[str, str]] = []
    chosen = pick(board, peers=board, on_skip=lambda i, why: skips.append((i.external_id, why)))
    assert chosen is None
    assert skips == [("1109", "its expected files are held by #1110, with no live path to advance")]


def test_a_fresh_loop_never_picks_the_ready_pr_issue_after_its_body_changes() -> None:
    """A loop just after a restart hand-off, with the body edited between looks."""
    shared = "- src/dev_org/core/fetch_retry.py\n"
    bodies = [shared, shared + "- tests/x.py\n"]
    started: list[str] = []

    def deliver(chosen: BoardIssue) -> None:
        started.append(chosen.external_id)

    for body in bodies:
        board = _board(body)
        loop = BoardLoop(fetch=lambda board=board: board, deliver=deliver, on_event=lambda *_: None)
        loop.run_once()
    assert "1110" not in started


class _ReadyPrGateway(FakeGateway):
    """A gateway double whose open pull requests include a ready one on ``branch``."""

    def __init__(self, *, branch: str, draft: bool) -> None:
        super().__init__(board=FakeBoard(title="Improve the docs"), git=FakeGit())
        self._prs = [{"number": "1112", "branch": branch, "draft": draft}]

    def list_open_prs(self) -> list[dict[str, object]]:
        return list(self._prs)


def test_the_guard_finds_only_a_ready_pr_on_the_branch() -> None:
    """A draft or another branch's PR does not stop the restart."""
    mine = "devorg/1-a"
    assert ready_pr_on_branch(_ReadyPrGateway(branch=mine, draft=False), branch=mine) == "1112"
    assert ready_pr_on_branch(_ReadyPrGateway(branch=mine, draft=True), branch=mine) is None
    assert ready_pr_on_branch(_ReadyPrGateway(branch="devorg/2-b", draft=False), branch=mine) is None
    assert ready_pr_on_branch(object(), branch=mine) is None


def test_a_delivery_never_restarts_a_branch_a_ready_pr_holds(tmp_path: pathlib.Path) -> None:
    """The conflicted branch is left as it is, and the delivery ends with the reason."""
    workspace, worktrees_root, branch = _conflicted_branch_repo(tmp_path, "GH-920")
    head = _git_out(workspace, "rev-parse", branch).strip()
    seen: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=_ReadyPrGateway(branch=branch, draft=False),
        engine=StartsFromFreshMainEngine(),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
        event_sink=seen.append,
    )
    with pytest.raises(DeliveryError, match=READY_PR_HOLDS_BRANCH):
        runner.deliver(external_id="GH-920")
    assert _git_out(workspace, "branch", "--list", "kept/*").strip() == ""
    assert _git_out(workspace, "rev-parse", branch).strip() == head
    ended = [r for r in seen if r.get("event_type") == "delivery.ended"]
    assert [r["payload"]["reason"] for r in ended] == [READY_PR_HOLDS_BRANCH]


#: The head of PR #1187 (issue #282) on 18 December, which carried a conflict send-back.
_HEAD_1187 = "ed96b1edba7f5f1b849a8a732973b926979243d6"


class _ReadyPrWithConflict:
    """PR #1187 as GitHub showed it: open, with an unanswered conflict send-back."""

    def __init__(self, *, draft: bool) -> None:
        self.draft = draft

    def list_open_prs(self) -> list[dict[str, object]]:
        branch = "devorg/282-unique-decision-numbers"
        return [{"number": "1187", "branch": branch, "draft": self.draft, "head_sha": _HEAD_1187}]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        assert pr == "1187"
        return []

    def issue_comments(self, external_id: str) -> list[str]:
        assert external_id == "1187"
        return [f"{CONFLICT_MARK}{_HEAD_1187} -->\nThis PR conflicts with main."]


def _issue_282(*, ready: bool) -> BoardIssue:
    body = "- decisions/README.md\n"
    return dataclasses.replace(issue("282", body=body), has_open_pr=True, has_ready_pr=ready)


def _picks_over_fresh_loops(*, draft: bool, runs: int) -> list[str]:
    """One fresh loop per look, as the hub ran them at 01:03, 01:26 and 01:41."""
    started: list[str] = []
    github = _ReadyPrWithConflict(draft=draft)

    def deliver(chosen: BoardIssue) -> None:
        started.append(chosen.external_id)

    for _ in range(runs):
        loop = BoardLoop(
            fetch=lambda: [_issue_282(ready=not draft)], deliver=deliver, on_event=lambda *_: None
        )
        loop.review_retry = ReviewRetry(source=sent_back_source(lambda: github))
        loop.run_once()
    return started


def test_a_conflict_on_a_ready_pr_is_never_picked_over_fresh_loops() -> None:
    """Issue #1648: issue #1550 was picked three times with ready PR #1633 after conflicts.

    Each conflict send-back released the ready PR, and each delivery stopped at
    once on it. Three fresh loops that each meet the conflict now pick nothing.
    """
    assert _picks_over_fresh_loops(draft=False, runs=3) == []


def test_the_held_conflict_names_why_it_waits() -> None:
    """The loop's skip line says the ready PR conflicts, so a person knows what to do."""
    assert "conflicts with main" in ready_withheld("1633", "CONFLICT", conflict=True)
    assert "changes_requested" in ready_withheld("1633", "CHANGES_REQUESTED", conflict=False)


def test_a_draft_sent_back_for_a_conflict_is_still_picked_again() -> None:
    """The guard leaves the draft path alone: a draft is work the engine continues."""
    assert _picks_over_fresh_loops(draft=True, runs=1) == ["282"]


def test_a_release_remembered_from_before_the_pr_turned_ready_is_dropped() -> None:
    """A send-back answered while the PR was a draft no longer clears the issue's flags."""
    sent = SentBack(pr="1187", review=Review(state="CONFLICT", submitted_at=_HEAD_1187))
    answered: dict[str, object] = {"282": sent}
    assert holds_ready_pr(_issue_282(ready=True), answered)
    assert answered == {}
    assert not holds_ready_pr(_issue_282(ready=False), {"282": sent})
