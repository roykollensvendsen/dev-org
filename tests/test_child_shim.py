"""The git wrapper names the test that started each git run (issue #5090)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import _live_folders_guard
import git_runs
import live_state_writes
from conftest import OPERATOR_HOME

if TYPE_CHECKING:
    import pytest


def _run(command: list[str], folder: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True, check=False)


def _run_git(tmp_path: Path, home: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "HOME": home, "DEVORG_GIT_SHIM_LOG": str(tmp_path / "runs.log")}
    return _run([str(git_runs.SHIM_DIR / "git"), *args], tmp_path, env)


def _this_test() -> str:
    return os.environ["PYTEST_CURRENT_TEST"].split(" (")[0]


def test_the_wrapper_logs_the_run_and_passes_git_through(tmp_path: Path) -> None:
    args = ("rev-parse", "--is-inside-work-tree")
    done = _run_git(tmp_path, str(tmp_path), *args)
    real = _run([os.environ["DEVORG_REAL_GIT"], *args], tmp_path, {**os.environ, "HOME": str(tmp_path)})
    (run,) = git_runs.read(tmp_path / "runs.log")
    assert (done.returncode, done.stdout, done.stderr) == (real.returncode, real.stdout, real.stderr)
    assert run.test == _this_test()
    assert (run.cwd, run.home, run.args) == (str(tmp_path), str(tmp_path), " ".join(args))


def test_git_on_the_suites_path_is_the_wrapper() -> None:
    found = subprocess.run(["sh", "-c", "command -v git"], capture_output=True, text=True, check=True)
    assert found.stdout.strip() == str(git_runs.SHIM_DIR / "git")


def test_a_change_under_a_git_run_names_its_test_as_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live_state_writes, "_RECORDS", [])
    changed = str(tmp_path / "repo" / ".git" / "config")
    runs = [git_runs.GitRun("tests/a.py::writes", str(tmp_path / "repo"), str(tmp_path), "init")]
    live_state_writes.record_outside(
        "changed", changed, None, suspects=("tests/a.py::writes", "tests/b.py::b")
    )
    assert _live_folders_guard.git_writer(changed, runs) == ("tests/a.py::writes", "")
    assert [r.writer for r in live_state_writes.records()] == ["tests/a.py::writes"]
    assert _live_folders_guard.git_writer("/elsewhere/file", runs) is None


def test_git_with_the_operators_home_shows_by_name_and_a_temporary_one_does_not(tmp_path: Path) -> None:
    _run_git(tmp_path, OPERATOR_HOME, "--version")
    _run_git(tmp_path, str(tmp_path), "--version")
    runs = git_runs.read(tmp_path / "runs.log")
    assert [run.test for run in git_runs.runs_with_home(runs, OPERATOR_HOME)] == [_this_test()]
    assert git_runs.writer(str(Path(OPERATOR_HOME) / ".gitconfig"), runs) == _this_test()
    assert git_runs.writer("/nowhere/else", runs) == ""
