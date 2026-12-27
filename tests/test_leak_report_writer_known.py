"""The session report tells a change with a known writer from one with suspects (DEL-R38, issue #5167).

A change only the folder snapshot saw, under a folder where a logged ``git``
run worked, has a known writer: the test that ran it. Any other such change
has only suspects. These tests drive the folder guard with one change of each
kind and read both lines and the count off the report.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import _live_folders_guard as guard
import child_process_starts
import git_runs
import live_state_writes

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_GIT = "suite/test_git.py::test_commits"
_OTHER = "suite/test_other.py::test_also_runs"


def _quiet(monkeypatch: pytest.MonkeyPatch, gits: list[git_runs.GitRun]) -> None:
    """No live child and no child lifetime, and only the given git runs."""
    monkeypatch.setattr(guard, "live_child_tests", tuple)
    monkeypatch.setattr(git_runs, "take", lambda: list(gits))
    monkeypatch.setattr(child_process_starts, "lifetimes", list)
    child_process_starts.take()
    child_process_starts.take_child_starts()
    child_process_starts.take_commands()


def _leak(folder: Path, file: Path) -> None:
    """Change ``file`` under ``folder`` and let the guard judge it with two tests running."""
    before = guard.snapshot((str(folder),))
    file.write_text("leak", encoding="utf-8")
    guard.judge(_GIT, before, guard.snapshot((str(folder),)), (_GIT, _OTHER))


def _line_for(report: str, path: Path) -> str:
    """The snapshot-only section's one line naming ``path``, not the later list of every write."""
    (line,) = [line for line in report.splitlines() if f"  {path}  (" in line and "(while " not in line]
    return line


def test_a_git_matched_change_has_a_writer_and_the_other_suspects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "operator-state"
    repo = folder / "repo"
    repo.mkdir(parents=True)
    for file in (repo / "by-git", folder / "by-nobody"):
        file.write_text("before", encoding="utf-8")
    live_state_writes.begin_session()
    _quiet(monkeypatch, [git_runs.GitRun(_GIT, str(repo), "", "commit")])
    try:
        _leak(folder, repo / "by-git")
        _leak(folder, folder / "by-nobody")
        report = live_state_writes.render()
        lines = report.splitlines()
    finally:
        live_state_writes.begin_session()
    assert f"(writer: {_GIT})" in _line_for(report, repo / "by-git"), report
    assert f"(suspects: {_GIT}, {_OTHER}" in _line_for(report, folder / "by-nobody"), report
    assert "2 changes seen only by the snapshot: 1 with a known writer, 1 with suspects" in lines, report
