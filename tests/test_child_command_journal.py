"""Each git and sh run is journalled with its times, so a folder change names its command (issue #5020).

The wrappers in ``child_shim/`` stand ahead of the real ``git`` and ``sh`` on
the suite's ``PATH``. With a log they run the real program as a child and add
its start and end time to the four fields of each line. When the folder check
finds a change no Python hook saw, the session report lists the runs that
started between the last check and the change.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import child_process_starts
import git_runs
import live_state_writes
from conftest import in_operator_folder

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _this_test() -> str:
    return os.environ["PYTEST_CURRENT_TEST"].split(" (")[0]


def _git(*args: str) -> int:
    """Run ``git`` as the suite's ``PATH`` finds it, and give its exit code."""
    return subprocess.run(["git", *args], capture_output=True, check=False).returncode


def test_a_git_child_is_journalled_with_its_test(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log = tmp_path / "runs.log"
    monkeypatch.setenv("DEVORG_GIT_SHIM_LOG", str(log))
    args = ("no-such-command-5020", "an argument")
    code = _git(*args)
    real = subprocess.run([os.environ["DEVORG_REAL_GIT"], *args], capture_output=True, check=False)
    (run,) = git_runs.read(log)
    assert code == real.returncode != 0
    assert run.test == _this_test()
    assert run.args == " ".join(args)
    assert 0 < run.start <= run.end <= time.time_ns()


def _quiet(monkeypatch: pytest.MonkeyPatch, log: Path) -> None:
    """No live child and no child lifetime, and fresh, empty run logs."""
    monkeypatch.setattr(guard, "live_child_tests", tuple)
    monkeypatch.setattr(child_process_starts, "lifetimes", list)
    monkeypatch.setenv("DEVORG_GIT_SHIM_LOG", str(log))
    monkeypatch.delenv("DEVORG_SHELL_SHIM_LOG", raising=False)
    monkeypatch.setenv(git_runs.JOURNAL_VARIABLE, str(log.with_suffix(".sh.log")))
    git_runs.take()
    git_runs.take_journal()
    child_process_starts.take()
    child_process_starts.take_child_starts()
    child_process_starts.take_commands()


def _report_after_a_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str]:
    """Run git before a clean check, between it and a change, and after the change; give the report."""
    folder = tmp_path / "operator-state"
    folder.mkdir()
    changed = folder / "by-git"
    changed.write_text("before", encoding="utf-8")
    live_state_writes.begin_session()
    _quiet(monkeypatch, tmp_path / "runs.log")
    test = _this_test()
    try:
        _git("version", "before-the-clean-check")
        clean = guard.snapshot((str(folder),))
        assert guard.judge(test, clean, clean, (test,)) == ([], "")
        _git("version", "in-the-window")
        subprocess.run(["sh", "-c", "exit 0", "in-the-window"], check=True)
        changed.write_text("leak", encoding="utf-8")
        after = guard.snapshot((str(folder),))
        time.sleep(0.01)
        _git("version", "after-the-change")
        # Only the journal's lines: drop what this process's own hook saw start.
        child_process_starts.take_commands()
        guard.judge(test, clean, after, (test,))
        return changed, live_state_writes.render()
    finally:
        live_state_writes.begin_session()


def test_a_snapshot_change_names_the_commands_in_its_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    changed, report = _report_after_a_change(tmp_path, monkeypatch)
    started = [line.strip() for line in report.splitlines() if line.strip().startswith("started: ")]
    assert f"{changed}" in report, report
    assert started[0].startswith(f"started: {_this_test()}: git version in-the-window (ran "), report
    assert any(": sh -c exit 0 in-the-window (ran " in line for line in started), report
    assert "before-the-clean-check" not in report, report
    assert "after-the-change" not in report, report


def test_the_command_journal_stays_in_the_session_folder() -> None:
    session = os.path.realpath(tempfile.gettempdir())
    for variable in ("DEVORG_GIT_SHIM_LOG", git_runs.JOURNAL_VARIABLE):
        log = os.path.realpath(os.environ[variable])
        assert log.startswith(session + os.sep), (variable, log)
        assert not in_operator_folder(log), (variable, log)
    assert os.environ["PATH"].split(os.pathsep)[0] == str(git_runs.SHIM_DIR)
    assert not in_operator_folder(git_runs.SHIM_DIR)
    for program in ("git", "sh"):
        found = subprocess.run(
            ["sh", "-c", f"command -v {program}"], capture_output=True, text=True, check=True
        )
        assert found.stdout.strip() == str(git_runs.SHIM_DIR / program)
