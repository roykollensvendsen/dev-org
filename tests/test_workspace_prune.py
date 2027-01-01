"""A merged delivery's workspace is removed, freeing room (issue #1225)."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from dev_org.core.delivery.workspace.workspace_prune import (
    KEPT_EVENT,
    REMOVED_EVENT,
    PullRequest,
    WorkspacePrune,
)

if TYPE_CHECKING:
    import pathlib


def _git(folder: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def _repo(tmp_path: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    _git(main, "config", "user.email", "t@example.com")
    _git(main, "config", "user.name", "t")
    (main / "a.txt").write_text("a\n")
    _git(main, "add", "a.txt")
    _git(main, "commit", "-q", "-m", "first")
    work = tmp_path / "work"
    work.mkdir()
    return main, work


def _workspace(main: pathlib.Path, work: pathlib.Path, name: str) -> tuple[pathlib.Path, str]:
    folder = work / name
    branch = f"devorg/{name}"
    _git(main, "worktree", "add", "-q", "-b", branch, str(folder))
    (folder / "b.txt").write_text(name + "\n")
    _git(folder, "add", "b.txt")
    _git(folder, "commit", "-q", "-m", "work")
    return folder, branch


def _run_git(folder: pathlib.Path, args: tuple[str, ...]) -> tuple[int, str]:
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=False)
    return done.returncode, done.stdout


Events = list[tuple[str, dict[str, object]]]


def _prune(work: pathlib.Path, prs: dict[str, PullRequest]) -> tuple[WorkspacePrune, Events]:
    events: Events = []
    prune = WorkspacePrune(
        work, git=_run_git, pull_request=prs.get, emit=lambda kind, payload: events.append((kind, payload))
    )
    return prune, events


def test_a_merged_clean_workspace_is_removed(tmp_path: pathlib.Path) -> None:
    main, work = _repo(tmp_path)
    folder, branch = _workspace(main, work, "7-done")
    prune, events = _prune(work, {branch: PullRequest("MERGED", _git(folder, "rev-parse", "HEAD"))})

    assert prune.run() == 1

    assert not folder.exists()
    assert str(folder) not in _git(main, "worktree", "list")
    [(kind, payload)] = events
    assert kind == REMOVED_EVENT
    assert payload["issue"] == "7"
    assert isinstance(payload["freed_bytes"], int)
    assert payload["freed_bytes"] > 0


def test_a_workspace_with_an_unpushed_commit_is_kept_once(tmp_path: pathlib.Path) -> None:
    main, work = _repo(tmp_path)
    folder, branch = _workspace(main, work, "8-more")
    pushed = _git(folder, "rev-parse", "HEAD")
    (folder / "c.txt").write_text("late\n")
    _git(folder, "add", "c.txt")
    _git(folder, "commit", "-q", "-m", "late")
    prune, events = _prune(work, {branch: PullRequest("MERGED", pushed)})

    assert prune.run() == 0
    assert prune.run() == 0

    assert folder.exists()
    assert events == [(KEPT_EVENT, {"issue": "8", "workspace": str(folder), "reason": "unpushed commit"})]


def test_a_workspace_with_an_uncommitted_change_is_kept(tmp_path: pathlib.Path) -> None:
    main, work = _repo(tmp_path)
    folder, branch = _workspace(main, work, "9-dirty")
    (folder / "a.txt").write_text("changed\n")
    prune, events = _prune(work, {branch: PullRequest("MERGED", _git(folder, "rev-parse", "HEAD"))})

    assert prune.run() == 0

    assert folder.exists()
    assert events[0][1]["reason"] == "uncommitted change"


def test_a_workspace_with_an_open_pull_request_is_kept(tmp_path: pathlib.Path) -> None:
    main, work = _repo(tmp_path)
    folder, branch = _workspace(main, work, "10-open")
    prune, events = _prune(work, {branch: PullRequest("OPEN", _git(folder, "rev-parse", "HEAD"))})

    assert prune.run() == 0

    assert folder.exists()
    assert events == [(KEPT_EVENT, {"issue": "10", "workspace": str(folder), "reason": "pull request open"})]


def test_a_workspace_with_a_closed_unmerged_pull_request_is_kept(tmp_path: pathlib.Path) -> None:
    main, work = _repo(tmp_path)
    folder, branch = _workspace(main, work, "11-closed")
    prune, events = _prune(work, {branch: PullRequest("CLOSED", _git(folder, "rev-parse", "HEAD"))})

    assert prune.run() == 0

    assert folder.exists()
    assert events[0][1]["reason"] == "pull request closed unmerged"


def test_a_workspace_without_a_pull_request_is_kept(tmp_path: pathlib.Path) -> None:
    main, work = _repo(tmp_path)
    folder, _branch = _workspace(main, work, "12-new")
    prune, events = _prune(work, {})

    assert prune.run() == 0

    assert folder.exists()
    assert events[0][1]["reason"] == "no pull request"
