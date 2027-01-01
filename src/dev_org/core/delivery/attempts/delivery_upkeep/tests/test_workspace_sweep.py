"""Workspaces of closed issues are removed, so the disk holds (issue #1788)."""

from __future__ import annotations

import os
import subprocess
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts.delivery_upkeep.sweep import (
    KEEP_FAILED_EVENT,
    REMOVED_EVENT,
    SWEPT_EVENT,
    SweepPorts,
    WorkspaceSweep,
)
from dev_org.entries.commands.work import workspace_round
from dev_org.entries.commands.work.workspace_round import WorkspaceRound

if TYPE_CHECKING:
    import pathlib

    import pytest

Events = list[tuple[str, dict[str, object]]]
NOW = datetime(2026, 12, 19, 1, 38, tzinfo=UTC)


def _git(folder: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def _run_git(folder: pathlib.Path, args: tuple[str, ...]) -> tuple[int, str]:
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=False)
    return done.returncode, done.stdout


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


def _workspace(main: pathlib.Path, work: pathlib.Path, name: str) -> pathlib.Path:
    folder = work / name
    _git(main, "worktree", "add", "-q", "-b", f"devorg/{name}", str(folder))
    return folder


def _sweep(work: pathlib.Path, closed: set[str], running: set[str]) -> tuple[WorkspaceSweep, Events]:
    events: Events = []
    ports = SweepPorts(
        git=_run_git,
        closed=closed.__contains__,
        running=running.__contains__,
        emit=lambda kind, payload: events.append((kind, payload)),
        now=lambda: NOW,
    )
    return WorkspaceSweep(work, ports), events


def test_a_closed_issue_s_worktree_is_removed_and_its_loose_work_kept(tmp_path: pathlib.Path) -> None:
    main, work = _repo(tmp_path)
    folder = _workspace(main, work, "1788-sweep")
    (folder / "b.txt").write_text("unpushed\n")
    _git(folder, "add", "b.txt")
    _git(folder, "commit", "-q", "-m", "unpushed")
    (folder / "c.txt").write_text("uncommitted\n")
    sweep, events = _sweep(work, {"1788"}, set())

    assert sweep.remove_issue("1788") == 1

    assert not folder.exists()
    tag = "partial/GH-1788/20261219T013800Z"
    assert _git(main, "tag", "--list", "partial/*") == tag
    assert set(_git(main, "ls-tree", "--name-only", tag).split()) == {"a.txt", "b.txt", "c.txt"}
    assert events[0][0] == REMOVED_EVENT
    assert events[0][1]["kept_tag"] == tag


def test_a_merged_clean_worktree_like_issue_1011_is_removed_without_a_tag(tmp_path: pathlib.Path) -> None:
    # On 19 Dec, 1011-any-open-pr-holds-issue sat clean after PR #1012 merged:
    # the prune of issue #1225 would have removed it, but nothing called it.
    main, work = _repo(tmp_path)
    folder = _workspace(main, work, "1011-any-open-pr-holds-issue")
    _git(main, "update-ref", "refs/remotes/origin/devorg/1011-any-open-pr-holds-issue", "HEAD")
    sweep, events = _sweep(work, {"1011"}, set())

    assert sweep.remove_issue("1011") == 1

    assert not folder.exists()
    assert _git(main, "tag", "--list") == ""
    assert events[0][1]["kept_tag"] is None


def test_the_night_sweep_removes_closed_issues_and_reports_the_space(tmp_path: pathlib.Path) -> None:
    main, work = _repo(tmp_path)
    closed = _workspace(main, work, "10-closed")
    still_open = _workspace(main, work, "11-open")
    held = _workspace(main, work, "12-running")
    sweep, events = _sweep(work, {"10", "12"}, {"12"})

    count, freed = sweep.sweep()

    assert count == 1
    assert freed > 0
    assert not closed.exists()
    assert still_open.exists()
    assert held.exists()
    assert events[-1] == (SWEPT_EVENT, {"removed": 1, "freed_bytes": freed, "work_root": str(work)})


def test_a_worktree_whose_loose_work_cannot_be_kept_stays(tmp_path: pathlib.Path) -> None:
    main, work = _repo(tmp_path)
    folder = _workspace(main, work, "1788-sweep")
    (folder / "c.txt").write_text("uncommitted\n")
    events: Events = []

    def refusing_tag(where: pathlib.Path, args: tuple[str, ...]) -> tuple[int, str]:
        return (1, "") if args[0] == "tag" else _run_git(where, args)

    ports = SweepPorts(
        git=refusing_tag,
        closed={"1788"}.__contains__,
        running=set[str]().__contains__,
        emit=lambda kind, payload: events.append((kind, payload)),
        now=lambda: NOW,
    )

    assert WorkspaceSweep(work, ports).remove_issue("1788") == 0

    assert folder.exists()
    assert [kind for kind, _ in events] == [KEEP_FAILED_EVENT]


def test_a_running_delivery_s_worktree_is_never_removed(tmp_path: pathlib.Path) -> None:
    main, work = _repo(tmp_path)
    folder = _workspace(main, work, "7-live")
    sweep, events = _sweep(work, {"7"}, {"7"})

    assert sweep.remove_issue("7") == 0

    assert folder.exists()
    assert events == []


def test_the_loop_round_removes_closed_worktrees_and_sweeps_once_a_night(tmp_path: pathlib.Path) -> None:
    main, work = _repo(tmp_path)
    closed = _workspace(main, work, "20-closed")
    still_open = _workspace(main, work, "21-open")
    old = NOW.timestamp() - 3 * 3600
    for folder in (closed, still_open):
        os.utime(folder, (old, old))
    events: Events = []
    loop_round = WorkspaceRound(work, lambda: {"21"}, lambda kind, payload: events.append((kind, payload)))

    assert loop_round(NOW.replace(hour=12)) == 1

    assert not closed.exists()
    assert still_open.exists()
    assert SWEPT_EVENT not in [kind for kind, _ in events]
    loop_round(NOW.replace(hour=2).astimezone())
    assert [kind for kind, _ in events].count(SWEPT_EVENT) == 1


def test_the_loop_round_removes_nothing_when_open_issues_cannot_be_read(tmp_path: pathlib.Path) -> None:
    main, work = _repo(tmp_path)
    folder = _workspace(main, work, "22-unknown")

    assert WorkspaceRound(work, lambda: None, lambda *_: None)(NOW) == 0

    assert folder.exists()


def test_two_worktrees_of_one_issue_each_keep_their_work_in_one_round(tmp_path: pathlib.Path) -> None:
    # On 20 Dec, issue #1668 had two worktrees, 1668-the-quality-tab-s-summary and
    # 1668-the-quality-tab-shows-grades. One round's clock is fixed, so both were
    # given partial/GH-1668/20261220T041429Z; the second git tag found the name
    # taken in the shared repository and wrote work.keep_failed.
    main, work = _repo(tmp_path)
    first = _workspace(main, work, "1668-the-quality-tab-s-summary")
    second = _workspace(main, work, "1668-the-quality-tab-shows-grades")
    (first / "summary.txt").write_text("loose\n")
    (second / "grades.txt").write_text("loose\n")
    sweep, events = _sweep(work, {"1668"}, set())

    assert sweep.remove_issue("1668") == 2, events

    assert not first.exists()
    assert not second.exists()
    assert [kind for kind, _ in events] == [REMOVED_EVENT, REMOVED_EVENT]
    tags = [str(payload["kept_tag"]) for _, payload in events]
    assert tags == ["partial/GH-1668/20261219T013800Z", "partial/GH-1668/20261219T013800Z-2"]
    assert "summary.txt" in _git(main, "ls-tree", "--name-only", tags[0]).split()
    assert "grades.txt" in _git(main, "ls-tree", "--name-only", tags[1]).split()


def test_two_loops_never_sweep_the_same_worktree_at_once(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # On 22 Dec a draining loop and the fresh loop beside it both swept closed issues.
    # Issue #2958's worktree was tagged twice, eight seconds apart, and issue #2961's
    # went away under the second loop's git tag, which wrote work.keep_failed.
    main, work = _repo(tmp_path)
    folder = _workspace(main, work, "2961-give-the-loop-that-picks")
    (folder / "guide.txt").write_text("loose\n")
    old = NOW.timestamp() - 3 * 3600
    os.utime(folder, (old, old))
    events: Events = []
    draining, fresh = (
        WorkspaceRound(work, set, lambda kind, payload: events.append((kind, payload))) for _ in range(2)
    )
    removed_by_fresh: list[int] = []

    def git_with_the_other_loop_beside_it(where: pathlib.Path, args: tuple[str, ...]) -> tuple[int, str]:
        if args[:2] == ("worktree", "remove") and not removed_by_fresh:
            removed_by_fresh.append(0)  # set first, so the other loop's own removal runs plainly
            removed_by_fresh[0] = fresh(NOW.replace(hour=12, minute=39))
        return _run_git(where, args)

    monkeypatch.setattr(workspace_round, "run_git", git_with_the_other_loop_beside_it)

    assert draining(NOW.replace(hour=12)) == 1

    assert removed_by_fresh == [0]
    assert [kind for kind, _ in events] == [REMOVED_EVENT]
    assert _git(main, "tag", "--list", "partial/*").splitlines() == ["partial/GH-2961/20261219T123800Z"]

    later = _workspace(main, work, "2962-next")
    os.utime(later, (old, old))
    assert fresh(NOW.replace(hour=12)) == 1, "the lock is free again once a round ends"
