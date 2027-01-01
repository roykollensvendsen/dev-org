"""A broken workspace is moved aside once, not retried every round (issue #1865).

Two closed issues' workspaces held a ``.git`` file naming a worktree record git
no longer had, so every round's keep step failed and wrote ``work.keep_failed``
again. These tests run the loop's own round: such a folder is moved into the
kept folder once, and a keep step that fails is not repeated until the folder
changes.
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts.delivery_upkeep.sweep import (
    KEEP_FAILED_EVENT,
    MOVED_ASIDE_EVENT,
    broken_link,
)
from dev_org.entries.commands.work.workspace_round import WorkspaceRound

if TYPE_CHECKING:
    import pytest

Events = list[tuple[str, dict[str, object]]]
#: Far enough ahead that no test folder counts as held by a running delivery.
LATER = datetime(2030, 6, 1, 12, 0, tzinfo=UTC)


def _git(folder: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=True)


def _worktree(tmp_path: pathlib.Path, name: str) -> tuple[pathlib.Path, pathlib.Path]:
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    _git(
        main,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.com",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "first",
    )
    work = tmp_path / "work"
    work.mkdir()
    folder = work / name
    _git(main, "worktree", "add", "-q", "-b", f"devorg/{name}", str(folder))
    return work, main / ".git" / "worktrees" / name


def _round(work: pathlib.Path) -> tuple[WorkspaceRound, Events]:
    events: Events = []
    return WorkspaceRound(work, set, lambda kind, payload: events.append((kind, payload))), events


def test_a_broken_gitfile_workspace_is_moved_aside(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = tmp_path / "state"
    monkeypatch.setenv("DEVORG_STATE_DIR", str(state))
    work, record = _worktree(tmp_path, "726-follow-is-log")
    folder = work / "726-follow-is-log"
    (folder / "notes.txt").write_text("loose work\n")
    shutil.rmtree(record)
    assert broken_link(folder)
    workspace_round, events = _round(work)

    for _ in range(3):
        workspace_round(LATER)

    assert not folder.exists()
    moved = [payload for kind, payload in events if kind == MOVED_ASIDE_EVENT]
    assert len(moved) == 1
    assert moved[0]["workspace"] == str(folder)
    assert "worktree record" in str(moved[0]["reason"])
    kept = pathlib.Path(str(moved[0]["to"]))
    assert kept.is_relative_to(state)
    assert (kept / "notes.txt").read_text() == "loose work\n"
    assert not any(kind == KEEP_FAILED_EVENT for kind, _ in events)


def test_a_broken_workspace_is_tried_once(tmp_path: pathlib.Path) -> None:
    work, record = _worktree(tmp_path, "772-failure-says-why")
    folder = work / "772-failure-says-why"
    (record / "index").write_bytes(b"not an index")
    assert not broken_link(folder)
    workspace_round, events = _round(work)

    for _ in range(3):
        workspace_round(LATER)

    failed = [payload for kind, payload in events if kind == KEEP_FAILED_EVENT]
    assert len(failed) == 1
    assert failed[0]["workspace"] == str(folder)
    assert folder.exists()

    (folder / "new.txt").write_text("something changed\n")
    workspace_round(LATER)

    assert sum(kind == KEEP_FAILED_EVENT for kind, _ in events) == 2
