"""The workspace folder sets a delivery's worktree up and takes it down (issue #1986).

Each test drives the functions directly against a throwaway git repository,
without the delivery runner, so the folder is shown to own the logic.
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess

import pytest

from dev_org.core.delivery.workspace.workspace import worktrees
from dev_org.foundation.state import forms
from dev_org.model.contracts.delivery_error import DeliveryError

GIT = shutil.which("git") or "git"


def _git(cwd: pathlib.Path, *args: str) -> str:
    done = subprocess.run([GIT, *args], cwd=cwd, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise DeliveryError(done.stderr.strip())
    return done.stdout


@pytest.fixture
def repo(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _git(workspace, "init", "-q", "-b", "main")
    _git(workspace, "config", "user.name", "t")
    _git(workspace, "config", "user.email", "t@example.invalid")
    (workspace / "README.md").write_text("hello\n")
    _git(workspace, "add", "README.md")
    _git(workspace, "commit", "-q", "-m", "init")
    return workspace


class _Runner:
    """Stands in for the runner: the active tree and what the guard saw."""

    def __init__(self, workspace: pathlib.Path) -> None:
        self.workspace = workspace
        self.active: pathlib.Path | None = None
        self.guarded: list[str] = []
        self.events: list[dict[str, object]] = []

    def git(self, *args: str) -> str:
        return _git(self.active or self.workspace, *args)

    def checkout(self) -> worktrees.Checkout:
        return worktrees.Checkout(self.workspace, _git, self.events.append)

    def setup(self, root: pathlib.Path) -> worktrees.WorktreeSetup:
        def activate(tree: pathlib.Path) -> None:
            self.active = tree

        return worktrees.WorktreeSetup(root, self.guarded.append, activate, lambda: root.parent / "claims")


def test_a_worktree_is_created_reused_and_removed(repo: pathlib.Path) -> None:
    runner, root, branch = _Runner(repo), forms.work_dir(), "feat/gh-1-thing"

    worktrees.ensure_worktree(runner.checkout(), runner.setup(root), branch)
    tree = root / branch
    assert runner.active == tree
    assert _git(tree, "rev-parse", "--abbrev-ref", "HEAD").strip() == branch

    (tree / "work.txt").write_text("kept\n")
    _git(tree, "add", "work.txt")
    _git(tree, "commit", "-q", "-m", "work")
    runner.active = None
    worktrees.ensure_worktree(runner.checkout(), runner.setup(root), branch)
    assert runner.active == tree
    assert (tree / "work.txt").read_text() == "kept\n"
    assert runner.guarded == [branch, branch]

    assert worktrees.remove_worktree(runner.checkout(), runner.setup(root), branch, git=runner.git)
    assert not tree.exists()
    assert f"worktree {tree}" not in _git(repo, "worktree", "list", "--porcelain")
    assert _git(repo, "branch", "--list", branch).strip()  # the branch and its commits stay
    assert runner.events
    assert not worktrees.remove_worktree(runner.checkout(), runner.setup(root), branch, git=runner.git)


def test_a_worktree_with_uncommitted_work_is_never_removed(repo: pathlib.Path) -> None:
    runner, root, branch = _Runner(repo), forms.work_dir(), "feat/gh-2-dirty"
    worktrees.ensure_worktree(runner.checkout(), runner.setup(root), branch)
    (root / branch / "loose.txt").write_text("unfinished\n")

    with pytest.raises(DeliveryError, match="uncommitted work"):
        worktrees.remove_worktree(runner.checkout(), runner.setup(root), branch, git=runner.git)
    assert (root / branch / "loose.txt").exists()


def test_a_clean_stale_holder_of_the_branch_is_released(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    runner, root, branch = _Runner(repo), tmp_path / "worktrees", "feat/gh-3-held"
    _git(repo, "branch", branch)
    holder = tmp_path / "old-checkout"
    _git(repo, "worktree", "add", str(holder), branch)

    worktrees.ensure_worktree(runner.checkout(), runner.setup(root), branch)
    assert runner.active == root / branch
    assert not holder.exists()


def test_a_dirty_holder_of_the_branch_is_refused(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    runner, root, branch = _Runner(repo), tmp_path / "worktrees", "feat/gh-4-busy"
    _git(repo, "branch", branch)
    holder = tmp_path / "busy-checkout"
    _git(repo, "worktree", "add", str(holder), branch)
    (holder / "README.md").write_text("edited\n")

    with pytest.raises(DeliveryError, match="uncommitted changes") as refused:
        worktrees.ensure_worktree(runner.checkout(), runner.setup(root), branch)
    assert refused.value.reason == "branch_held_live"
    assert holder.exists()


def test_the_shared_workspace_is_checked_out_onto_the_branch(repo: pathlib.Path) -> None:
    runner, branch = _Runner(repo), "feat/gh-5-shared"
    worktrees.ensure_shared_workspace(runner.checkout(), branch, git=runner.git, guard=runner.guarded.append)
    assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip() == branch
    assert runner.guarded == [branch]


def test_the_delivery_identity_is_set_in_the_tree(repo: pathlib.Path) -> None:
    worktrees.apply_delivery_identity(_Runner(repo).git)
    assert _git(repo, "config", "user.name").strip() == "dev-org"
    assert _git(repo, "config", "user.email").strip() == "dev-org@users.noreply.github.com"


def test_the_preparing_steps_run_in_order_and_skip_a_fresh_start() -> None:
    ran: list[str] = []
    steps = worktrees.PrepareSteps(
        hold=lambda: ran.append("hold"),
        checkout=lambda: ran.append("checkout"),
        catch_up=lambda: ran.append("catch_up"),
        identity=lambda: ran.append("identity"),
        started_fresh=lambda: True,
        reapply=lambda: ran.append("reapply"),
    )
    worktrees.ensure_clean_workspace(steps)
    assert ran == ["hold", "checkout", "catch_up", "identity"]


def test_the_workspace_folder_never_imports_the_runner() -> None:
    source = pathlib.Path(worktrees.__file__).read_text(encoding="utf-8")
    assert "dev_org.core.delivery.steps.delivery " not in source
    assert "dev_org.core.delivery.steps.delivery." not in source
    assert "from dev_org.core.delivery.steps import delivery" not in source
