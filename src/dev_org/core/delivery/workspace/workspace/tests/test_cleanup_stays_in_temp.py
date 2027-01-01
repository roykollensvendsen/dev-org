"""Under a test, worktree clean-up stays inside the test's temporary state folder (DEL-R38).

DEL-R38 says that under a test dev-org's folders are temporary ones and that
clean-up refuses anything outside them. A wrongly set-up test could otherwise
point the housekeeping at a working copy in the operator's live state folder
and move it away, erasing uncommitted work (DEL-R37). These tests use
throwaway repositories and a pretend live state folder.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery.workspace.workspace import housekeeping

if TYPE_CHECKING:
    import pathlib

GIT = shutil.which("git") or "git"


def _git(cwd: pathlib.Path, *args: str) -> str:
    done = subprocess.run([GIT, *args], cwd=cwd, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise AssertionError(done.stderr.strip())
    return done.stdout


def _repo(tmp_path: pathlib.Path) -> pathlib.Path:
    repo = tmp_path / "workspace"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    return repo


def _worktree(repo: pathlib.Path, root: pathlib.Path, name: str) -> pathlib.Path:
    tree = root / name
    root.mkdir(parents=True, exist_ok=True)
    _git(repo, "worktree", "add", "-q", "-b", f"devorg/{name}", str(tree))
    (tree / "unsaved.txt").write_text("uncommitted work\n")
    return tree


@pytest.fixture(autouse=True)
def test_state(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """The test's own temporary state folder, with no worktree root override."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "test-home"))
    monkeypatch.delenv("DEVORG_STATE_DIR", raising=False)
    monkeypatch.delenv("DEVORG_WORKTREES_ROOT", raising=False)
    return tmp_path / "test-home" / "dev-org"


def _live_work(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """A pretend live work folder that a wrongly set-up test names as its worktree root."""
    live = tmp_path / "operator" / ".local" / "state" / "dev-org" / "work" / "devorg"
    monkeypatch.setenv("DEVORG_WORKTREES_ROOT", str(live))
    return live


def test_a_worktree_outside_the_test_state_is_refused_and_named(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Under a test, removal outside the test's state folder is refused, naming path and reason (AC1)."""
    repo = _repo(tmp_path)
    tree = _worktree(repo, _live_work(tmp_path, monkeypatch), "1-thing")

    with caplog.at_level(logging.ERROR, logger=housekeeping.__name__):
        housekeeping.remove_worktree(str(repo), str(tree))

    assert tree.is_dir()
    assert str(tree) in caplog.text
    assert "a test is running" in caplog.text
    assert "temporary state folder" in caplog.text


def test_the_pretend_live_state_folder_is_left_untouched(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing in a pretend live state folder is moved, kept aside or pruned (AC3)."""
    repo = _repo(tmp_path)
    live = _live_work(tmp_path, monkeypatch)
    tree = _worktree(repo, live, "2-thing")
    before = sorted(str(p.relative_to(live)) for p in live.rglob("*"))

    housekeeping.remove_worktree(str(repo), str(tree))

    assert sorted(str(p.relative_to(live)) for p in live.rglob("*")) == before
    assert (tree / "unsaved.txt").read_text() == "uncommitted work\n"
    assert f"worktree {tree}" in _git(repo, "worktree", "list", "--porcelain")


def test_a_worktree_inside_the_test_state_is_still_removed(
    tmp_path: pathlib.Path, test_state: pathlib.Path
) -> None:
    """Under a test, a worktree inside the test's own work folder is removed as before (AC2)."""
    repo = _repo(tmp_path)
    tree = _worktree(repo, test_state / "work" / "devorg", "3-thing")

    housekeeping.remove_worktree(str(repo), str(tree))

    assert not tree.exists()
    assert f"worktree {tree}" not in _git(repo, "worktree", "list", "--porcelain")


def test_outside_a_test_the_same_paths_are_removed_as_today(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the test marker, a worktree under the root override is removed as before (AC2)."""
    repo = _repo(tmp_path)
    tree = _worktree(repo, _live_work(tmp_path, monkeypatch), "4-thing")
    monkeypatch.delenv("PYTEST_CURRENT_TEST")

    housekeeping.remove_worktree(str(repo), str(tree))

    assert not tree.exists()
    assert f"worktree {tree}" not in _git(repo, "worktree", "list", "--porcelain")
