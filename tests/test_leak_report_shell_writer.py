"""A change under a logged shell run names that run's test as its writer (DEL-R38, issue #5193).

A shell wrapper logs its runs in the same four fields the ``git`` wrapper
does, to the log ``DEVORG_SHELL_SHIM_LOG`` names. These tests write such a
log, let the folder guard judge a change under the run's folder and one
outside it, and read the lines and the count off the session report. The
last one lets the suite's own wrapper write the log for a real shell script
(issue #5444).
"""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import child_process_starts
import git_runs
import live_state_writes

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_SHELL = "suite/test_script.py::test_runs_a_script"
_GIT = "suite/test_git.py::test_commits"
_OTHER = "suite/test_other.py::test_also_runs"


def _quiet(monkeypatch: pytest.MonkeyPatch, log: Path) -> None:
    """No live child and no child lifetime, and a fresh, empty shell run log."""
    monkeypatch.setattr(guard, "live_child_tests", tuple)
    monkeypatch.setattr(child_process_starts, "lifetimes", list)
    log.write_text("", encoding="utf-8")
    monkeypatch.setenv("DEVORG_SHELL_SHIM_LOG", str(log))
    git_runs.take()
    child_process_starts.take()
    child_process_starts.take_child_starts()
    child_process_starts.take_commands()


def _log_shell_run(log: Path, folder: Path) -> None:
    """Add the line a shell wrapper writes for one run of ``_SHELL`` in ``folder``."""
    with log.open("a", encoding="utf-8") as handle:
        handle.write(f"{_SHELL}\t{folder}\t\t-c ./setup.sh\n")


def _leak(folder: Path, file: Path) -> None:
    """Change ``file`` under ``folder`` and let the guard judge it with two tests running."""
    before = guard.snapshot((str(folder),))
    file.write_text("leak", encoding="utf-8")
    guard.judge(_SHELL, before, guard.snapshot((str(folder),)), (_SHELL, _OTHER))


def _line_for(report: str, path: Path) -> str:
    """The snapshot-only section's one line naming ``path``, not the later list of every write."""
    (line,) = [line for line in report.splitlines() if f"  {path}  (" in line and "(while " not in line]
    return line


def _report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run_folder: str) -> tuple[Path, str]:
    """The report after one change under ``run_folder`` and one outside it, with a shell run there."""
    folder = tmp_path / "operator-state"
    (folder / run_folder).mkdir(parents=True)
    inside, outside = folder / run_folder / "by-shell", folder / "by-nobody"
    for file in (inside, outside):
        file.write_text("before", encoding="utf-8")
    live_state_writes.begin_session()
    log = tmp_path / "shell-runs.log"
    _quiet(monkeypatch, log)
    try:
        _log_shell_run(log, folder / run_folder)
        _leak(folder, inside)
        _log_shell_run(log, folder / run_folder)
        _leak(folder, outside)
        return folder, live_state_writes.render()
    finally:
        live_state_writes.begin_session()


def test_a_change_under_a_logged_shell_run_names_its_test_as_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, report = _report(tmp_path, monkeypatch, "script")
    assert f"(writer: {_SHELL})" in _line_for(report, folder / "script" / "by-shell"), report


def test_a_change_outside_every_logged_run_keeps_its_suspects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, report = _report(tmp_path, monkeypatch, "script")
    line = _line_for(report, folder / "by-nobody")
    assert f"(suspects: {_OTHER}, {_SHELL}" in line, report
    assert "writer:" not in line, report


def test_the_known_writer_count_adds_shell_writers_to_git_writers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "operator-state"
    for name in ("repo", "script"):
        (folder / name).mkdir(parents=True)
        (folder / name / "file").write_text("before", encoding="utf-8")
    (folder / "by-nobody").write_text("before", encoding="utf-8")
    live_state_writes.begin_session()
    log = tmp_path / "shell-runs.log"
    _quiet(monkeypatch, log)
    real_take, git_run = git_runs.take, git_runs.GitRun(_GIT, str(folder / "repo"), "", "commit")
    monkeypatch.setattr(git_runs, "take", lambda: [git_run, *real_take()])
    try:
        _leak(folder, folder / "repo" / "file")
        _log_shell_run(log, folder / "script")
        _leak(folder, folder / "script" / "file")
        _leak(folder, folder / "by-nobody")
        lines = live_state_writes.render().splitlines()
    finally:
        live_state_writes.begin_session()
    assert "3 changes seen only by the snapshot: 2 with a known writer, 1 with suspects" in lines, lines


def test_a_test_whose_shell_script_writes_a_guarded_folder_is_named_its_one_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "operator-state"
    (folder / "script").mkdir(parents=True)
    (folder / "script" / "setup.sh").write_text("echo leak > by-shell\n", encoding="utf-8")
    monkeypatch.setattr(live_state_writes, "_RECORDS", [])
    _quiet(monkeypatch, tmp_path / "shell-runs.log")
    this = os.environ["PYTEST_CURRENT_TEST"].split(" (")[0]
    before = guard.snapshot((str(folder),))
    subprocess.run(["sh", "setup.sh"], cwd=folder / "script", check=True)
    guard.judge(this, before, guard.snapshot((str(folder),)), (this, _OTHER))
    report = live_state_writes.render()
    assert f"(writer: {this})" in _line_for(report, folder / "script" / "by-shell"), report
    # The new file and the folder it changed are both put down to the test alone.
    assert "2 changes seen only by the snapshot: 2 with a known writer, 0 with suspects" in report, report
