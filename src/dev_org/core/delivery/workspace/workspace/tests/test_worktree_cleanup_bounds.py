"""The worktree removers touch only dev-org's own folders (DEL-R38, epic #653).

DEL-R38 says clean-up refuses anything outside dev-org's own folders, and
DEL-R10/BOX-R1 say dev-org changes only the working copies it made. Both
:func:`housekeeping.remove_worktree` and :func:`worktrees.remove_worktree` move
the folder they are given into the keep tree and prune git's entry, so a wrong
path reaching either would move the operator's own checkout, or a worktree
another session made, away from where it works. They must therefore act only
on a folder inside the work folder, the legacy worktrees folder or a
``DEVORG_WORKTREES_ROOT`` override, and leave any other folder where it is
with a warning that names it. This file proves the bound with throwaway
repositories whose worktrees sit outside those folders.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery.workspace.workspace import housekeeping, worktrees
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    import pathlib

GIT = shutil.which("git") or "git"


def _git(cwd: pathlib.Path, *args: str) -> str:
    done = subprocess.run([GIT, *args], cwd=cwd, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise AssertionError(done.stderr.strip())
    return done.stdout


@pytest.fixture(autouse=True)
def state(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give every test its own dev-org state folder, and no root override."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("DEVORG_WORKTREES_ROOT", raising=False)


@pytest.fixture
def legacy(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """The legacy worktrees folder, pointed at a throwaway place."""
    # Inside the test's state folder: under a test clean-up refuses anything else.
    legacy = tmp_path / "state" / "dev-org" / "legacy-worktrees"
    monkeypatch.setattr(forms, "legacy_worktrees_dir", lambda: legacy)
    return legacy


def _repo(tmp_path: pathlib.Path) -> pathlib.Path:
    repo = tmp_path / "workspace"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "user.email", "t@example.invalid")
    (repo / "README.md").write_text("hello\n")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-q", "-m", "init")
    return repo


def _worktree(repo: pathlib.Path, at: pathlib.Path, branch: str) -> pathlib.Path:
    _git(repo, "branch", branch)
    _git(repo, "worktree", "add", str(at), branch)
    return at


def _checkout(repo: pathlib.Path) -> worktrees.Checkout:
    return worktrees.Checkout(repo, _git, lambda _event: None)


def _setup(root: pathlib.Path, tmp_path: pathlib.Path) -> worktrees.WorktreeSetup:
    return worktrees.WorktreeSetup(root, lambda _b: None, lambda _p: None, lambda: tmp_path / "claims")


def test_housekeeping_leaves_a_worktree_outside_dev_orgs_folders(
    tmp_path: pathlib.Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A folder outside the work and legacy folders is left, and its path is named."""
    repo = _repo(tmp_path)
    branch = "feat/gh-1-thing"
    outside = _worktree(repo, tmp_path / "operator-checkout", branch)

    with caplog.at_level(logging.WARNING, logger="dev_org.core.workspace.housekeeping"):
        housekeeping.remove_worktree(str(repo), str(outside))

    assert outside.is_dir()
    assert f"worktree {outside}" in _git(repo, "worktree", "list", "--porcelain")
    assert str(outside) in caplog.text


def test_worktrees_leaves_a_worktree_outside_dev_orgs_folders(
    tmp_path: pathlib.Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A delivery worktree outside the work and legacy folders is left, and named."""
    repo = _repo(tmp_path)
    branch = "feat/gh-1-thing"
    outside_root = tmp_path / "somewhere-else"
    tree = _worktree(repo, outside_root / branch, branch)

    with caplog.at_level(logging.WARNING, logger="dev_org.core.workspace.worktrees"):
        assert (
            worktrees.remove_worktree(
                _checkout(repo), _setup(outside_root, tmp_path), branch, git=lambda *_args: ""
            )
            is False
        )

    assert tree.is_dir()
    assert f"worktree {tree}" in _git(repo, "worktree", "list", "--porcelain")
    assert str(tree) in caplog.text


def test_worktrees_removes_a_clean_worktree_inside_the_work_folder(tmp_path: pathlib.Path) -> None:
    """A clean delivery worktree inside the work folder is still moved and pruned (AC2)."""
    repo = _repo(tmp_path)
    branch = "feat/gh-2-thing"
    work = forms.work_dir()
    work.mkdir(parents=True, exist_ok=True)
    tree = _worktree(repo, work / branch, branch)

    assert (
        worktrees.remove_worktree(_checkout(repo), _setup(work, tmp_path), branch, git=lambda *_args: "")
        is True
    )

    assert not tree.exists()
    assert f"worktree {tree}" not in _git(repo, "worktree", "list", "--porcelain")


def test_worktrees_removes_a_worktree_inside_the_legacy_folder(
    tmp_path: pathlib.Path, legacy: pathlib.Path
) -> None:
    """A worktree inside the legacy folder is still removed (AC3)."""
    repo = _repo(tmp_path)
    branch = "feat/gh-3-thing"
    legacy.mkdir(parents=True, exist_ok=True)
    tree = _worktree(repo, legacy / branch, branch)

    assert (
        worktrees.remove_worktree(_checkout(repo), _setup(legacy, tmp_path), branch, git=lambda *_args: "")
        is True
    )

    assert not tree.exists()
    assert f"worktree {tree}" not in _git(repo, "worktree", "list", "--porcelain")


def test_housekeeping_removes_a_worktree_inside_the_legacy_folder(
    tmp_path: pathlib.Path, legacy: pathlib.Path
) -> None:
    """The housekeeping remover still removes a worktree inside the legacy folder (AC3)."""
    repo = _repo(tmp_path)
    branch = "feat/gh-4-thing"
    legacy.mkdir(parents=True, exist_ok=True)
    tree = _worktree(repo, legacy / branch, branch)

    housekeeping.remove_worktree(str(repo), str(tree))

    assert not tree.exists()
    assert f"worktree {tree}" not in _git(repo, "worktree", "list", "--porcelain")
