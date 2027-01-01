"""Two live attempts never share one working copy (DEL-R30, issue #5085).

Each test drives the worktree functions against a throwaway git repository,
so the guard holds whatever order the tests run in.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery.workspace.workspace import worktrees
from dev_org.model.contracts.delivery_error import DeliveryError

if TYPE_CHECKING:
    import pathlib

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


def _prepare(workspace: pathlib.Path, root: pathlib.Path, branch: str) -> pathlib.Path:
    active: list[pathlib.Path] = []
    checkout = worktrees.Checkout(workspace, _git, lambda _event: None)
    setup = worktrees.WorktreeSetup(root, lambda _branch: None, active.append, lambda: root.parent / "claims")
    worktrees.ensure_worktree(checkout, setup, branch)
    return active[-1]


def test_two_issues_get_separate_copies(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    root = tmp_path / "work"
    first = _prepare(repo, root, "feat/gh-1-one")
    second = _prepare(repo, root, "feat/gh-2-two")

    assert first != second
    (first / "one.txt").write_text("first\n")
    (second / "two.txt").write_text("second\n")
    assert not (second / "one.txt").exists()
    assert not (first / "two.txt").exists()


def test_a_held_copy_is_refused_and_kept(repo: pathlib.Path, tmp_path: pathlib.Path) -> None:
    root, branch = tmp_path / "work", "feat/gh-3-three"
    held = _prepare(repo, root, branch)
    (held / "unsaved.txt").write_text("in progress\n")
    _git(repo, "worktree", "lock", "--reason", "attempt gh-3-a1", str(held))

    with pytest.raises(DeliveryError, match="attempt gh-3-a1") as refused:
        _prepare(repo, root, branch)

    assert refused.value.reason == "branch_held_live"
    assert (held / "unsaved.txt").read_text() == "in progress\n"
    assert "unsaved.txt" in _git(held, "status", "--porcelain")
