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
from dev_org.core.ready_pr_guard import READY_PR_HOLDS_BRANCH, ready_pr_on_branch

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
