"""A branch that cannot catch up with main restarts from main (issue #5938, DEL-R12).

After a partial attempt the next attempt carries on the same branch and pull
request, brought up to date with main. When that rebase fails, the attempt
starts from the newest main instead, in a new pull request: the old head is
tagged ``partial/GH-<issue>/<time>`` before its draft closes (GIT-R32), and
one log line says why. A branch that rebases cleanly carries on as before.
"""

from __future__ import annotations

import pathlib
from typing import TYPE_CHECKING, Any

from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    FakeBoard,
    FakeEngine,
    FakeGateway,
    FakeGit,
    StartsFromFreshMainEngine,
    _conflicted_branch_repo,
    _git,
    _git_out,
    _worktree_repo,
)
from dev_org.core.delivery.workspace.workspace import rebase, worktrees
from dev_org.model.names.branches import delivery_branch

if TYPE_CHECKING:
    import pytest

_OLD_DRAFT = "PR-7"


class _DraftGit(FakeGit):
    """A pull request double holding one open draft, which it tags and closes on release."""

    def __init__(self, *, origin: pathlib.Path, branch: str) -> None:
        """Start with the earlier attempt's draft open on ``branch``."""
        super().__init__()
        self.origin = origin
        self.prs[branch] = _OLD_DRAFT
        self.drafts[branch] = True
        self.labels[branch] = ["partial"]
        self.steps: list[tuple[str, str]] = []
        self.opened_count = 0

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: tuple[str, ...]) -> str:
        """Open a new number for a branch with no open pull request, like GitHub."""
        existing = self.find_pr(branch=branch)
        if existing is None:
            self.opened_count += 1
            self.prs[branch] = f"PR-{100 + self.opened_count}"
        return super().open_pr(branch=branch, title=title, body=body, draft=draft, labels=labels)

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Tag ``head_sha`` on origin, then close the draft, keeping the order seen."""
        del branch
        tag = f"partial/{issue}/20261230T120000Z"
        _git(self.origin, "tag", tag, head_sha)
        self.steps.append(("tag", tag))
        self.prs = {name: number for name, number in self.prs.items() if number != pr}
        self.steps.append(("close", pr))
        return tag


class _DraftGateway(FakeGateway):
    """A gateway double that finds and releases the open draft through its git double."""

    git: _DraftGit

    def find_pr(self, *, branch: str) -> str | None:
        """The open pull request on ``branch``, or None."""
        return self.git.find_pr(branch=branch)

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Rewrite the body of a continued pull request through the git double."""
        for branch, number in self.git.prs.items():
            if number == pr:
                self.git.bodies[branch] = body

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Release through the git double."""
        return self.git.release_partial_pr(pr=pr, branch=branch, head_sha=head_sha, issue=issue)


def _runner(
    workspace: pathlib.Path, root: pathlib.Path, gateway: _DraftGateway, engine: Any
) -> tuple[DeliveryRunner, list[dict[str, object]]]:
    """A delivery runner on the throwaway repository, and the trace it writes."""
    seen: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=engine,
        engine_budget_s=30,
        worktrees_root=root,
        event_sink=seen.append,
    )
    return runner, seen


def _origin(workspace: pathlib.Path) -> pathlib.Path:
    """The bare origin repository the workspace pushes to."""
    return pathlib.Path(_git_out(workspace, "remote", "get-url", "origin").strip())


def test_a_branch_that_cannot_rebase_starts_again_from_main(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed rebase tags the old head, closes the old draft and opens a new one from main."""
    workspace, root, branch = _conflicted_branch_repo(tmp_path, "GH-5938")
    _git(workspace, "push", "origin", branch)
    worktrees.record_remote_branch(branch)  # the earlier attempt was dev-org's (GIT-R2)
    old_head = _git_out(workspace, "rev-parse", branch).strip()
    origin = _origin(workspace)
    git = _DraftGit(origin=origin, branch=branch)
    runner, seen = _runner(
        workspace,
        root,
        _DraftGateway(board=FakeBoard(title="Improve the docs"), git=git),
        StartsFromFreshMainEngine(),
    )

    result = runner.deliver(external_id="GH-5938")

    # AC1: the attempt starts from the newest main, and a new pull request opens.
    newest_main = _git_out(workspace, "rev-parse", "origin/main").strip()
    assert _git_out(workspace, "merge-base", "--is-ancestor", newest_main, branch) == ""
    assert old_head not in _git_out(workspace, "rev-list", branch)
    assert "main moved under" in _git_out(workspace, "show", f"{branch}:docs/app.py")
    assert result["pr"] not in {"", None, _OLD_DRAFT}
    # AC2: the old head is tagged before its draft closes, and one line says why.
    assert git.steps == [("tag", "partial/GH-5938/20261230T120000Z"), ("close", _OLD_DRAFT)]
    assert _git_out(origin, "rev-parse", "partial/GH-5938/20261230T120000Z").strip() == old_head
    restarted = [r for r in seen if r.get("event_type") == "attempt.restarted"]
    assert len(restarted) == 1
    assert restarted[0]["payload"]["reason"] == rebase.RESTART_REASON  # type: ignore[index]
    why = [line for line in capsys.readouterr().err.splitlines() if "starts again from main" in line]
    assert len(why) == 1
    assert "could not catch up with main" in why[0]


def test_a_branch_that_rebases_cleanly_carries_on_in_its_own_pull_request(tmp_path: pathlib.Path) -> None:
    """AC3: a clean rebase keeps the earlier work and the same open draft."""
    workspace, root = _worktree_repo(tmp_path)
    branch = delivery_branch("GH-5939", "improve the docs")
    _git(workspace, "checkout", "-b", branch)
    (workspace / "docs" / "branch.md").write_text("earlier work\n", encoding="utf-8")
    _git(workspace, "add", "docs/branch.md")
    _git(workspace, "commit", "-m", "feat: Carry forward the earlier attempt's work")
    _git(workspace, "push", "origin", branch)
    worktrees.record_remote_branch(branch)  # the earlier attempt was dev-org's (GIT-R2)
    _git(workspace, "checkout", "main")
    (workspace / "docs" / "README.md").write_text("Docs root.\nMain moved.\n", encoding="utf-8")
    _git(workspace, "commit", "-am", "fix: Main moves under the delivery")
    _git(workspace, "push", "origin", "main")
    git = _DraftGit(origin=_origin(workspace), branch=branch)
    runner, seen = _runner(
        workspace, root, _DraftGateway(board=FakeBoard(title="Improve the docs"), git=git), FakeEngine()
    )

    result = runner.deliver(external_id="GH-5939")

    assert result["pr"] == _OLD_DRAFT
    assert git.steps == []
    assert _git_out(workspace, "show", f"{branch}:docs/branch.md") == "earlier work\n"
    kinds = [record.get("event_type") for record in seen]
    assert "attempt.caught_up" in kinds
    assert "attempt.restarted" not in kinds
