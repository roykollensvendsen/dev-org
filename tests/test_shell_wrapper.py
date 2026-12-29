"""The suite's own ``sh`` and ``bash`` wrappers log every shell run (DEL-R38, issue #5568).

The suite puts the wrappers in ``child_shim/`` first on ``PATH`` and points
them at the real shells and at a shell run log. These tests use the wrappers
exactly as the suite installed them: a shell started by its name is logged
with its test, runs as the real shell would, and a file it changes in a
guarded folder is put down to that one test.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import _live_folders_guard as guard
import child_process_starts
import git_runs
import live_state_writes
import pytest

_SCRIPT = 'read line; printf "%s|%s\\n" "$line" "$1"; echo oops >&2; exit 7'
_ARGS = ("-c", _SCRIPT, "name", "first")
_OTHER = "suite/test_other.py::test_also_runs"


def _this_test() -> str:
    return os.environ["PYTEST_CURRENT_TEST"].split(" (")[0]


def _run(shell: str, folder: Path) -> tuple[int, str, str]:
    """The exit code, output and error output of ``_ARGS`` run by ``shell`` in ``folder``."""
    done = subprocess.run(
        [shell, *_ARGS], cwd=folder, input="hello\n", capture_output=True, text=True, check=False
    )
    return done.returncode, done.stdout, done.stderr


@pytest.mark.parametrize("shell", ["sh", "bash"])
def test_the_suite_puts_the_shell_wrappers_first_on_path(shell: str) -> None:
    assert shutil.which(shell) == str(git_runs.SHIM_DIR / shell)
    real = os.environ[f"DEVORG_REAL_{shell.upper()}"]
    assert Path(real).resolve().parent != git_runs.SHIM_DIR.resolve()
    assert os.environ["DEVORG_SHELL_SHIM_LOG"] != os.environ["DEVORG_GIT_SHIM_LOG"]


@pytest.mark.parametrize("shell", ["sh", "bash"])
def test_a_wrapped_shell_runs_as_the_real_one_and_is_logged(shell: str, tmp_path: Path) -> None:
    git_runs.take()
    wrapped = _run(shell, tmp_path)
    real = _run(os.environ[f"DEVORG_REAL_{shell.upper()}"], tmp_path)
    assert wrapped == real == (7, "hello|first\n", "oops\n")
    runs = [run for run in git_runs.take() if run.args == " ".join(_ARGS)]
    # The shell logs its folder's real path, where the temporary folder may lie behind a link.
    logged = [(run.test, os.path.realpath(run.cwd)) for run in runs]
    assert logged == [(_this_test(), os.path.realpath(tmp_path))]


@pytest.mark.parametrize("shell", ["sh", "bash"])
def test_a_wrapped_shell_adds_no_output_where_path_holds_no_programs(shell: str, tmp_path: Path) -> None:
    """The wrapper needs no other program, and still logs a script of several lines on one line."""
    git_runs.take()
    script = "echo one\n\techo 'a *'"
    env = {**os.environ, "PATH": str(tmp_path)}
    done = subprocess.run(
        [str(git_runs.SHIM_DIR / shell), "-c", script], env=env, capture_output=True, text=True, check=False
    )
    assert (done.returncode, done.stdout, done.stderr) == (0, "one\na *\n", "")
    logged = [run.args for run in git_runs.take() if run.test == _this_test()]
    assert logged == ["-c echo one echo 'a *'"]


def test_the_real_shell_is_found_past_an_outer_suites_wrapper(monkeypatch: pytest.MonkeyPatch) -> None:
    """A pytest in a copy of the repository never takes the outer wrapper for the real shell."""
    monkeypatch.setenv(
        "PATH", os.pathsep.join((str(git_runs.SHIM_DIR), os.environ["DEVORG_REAL_SH"].rsplit("/", 1)[0]))
    )
    assert git_runs.real_program("sh") == shutil.which("sh", path=os.environ["PATH"].split(os.pathsep, 1)[1])


@pytest.mark.parametrize("shell", ["sh", "bash"])
def test_a_wrapped_shell_keeps_the_name_it_was_started_by(shell: str) -> None:
    """A ``pgrep`` for ``bash script`` still finds a shell the wrapper ran."""
    done = subprocess.run(
        [shell, "-c", 'tr "\\0" " " < /proc/$$/cmdline'], capture_output=True, text=True, check=True
    )
    assert done.stdout.split(" ")[0] == shell


def _quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    """No live child and no child lifetime, and only this test's logged runs from now on.

    A parallel worker shares the shell run log, and its shell runs in the
    repository root lie above this test's folder wherever the temporary
    folder is inside the repository, so they are left out.
    """
    monkeypatch.setattr(guard, "live_child_tests", tuple)
    monkeypatch.setattr(child_process_starts, "lifetimes", list)
    real_take, test = git_runs.take, _this_test()
    monkeypatch.setattr(git_runs, "take", lambda: [run for run in real_take() if run.test == test])
    git_runs.take()
    child_process_starts.take()
    child_process_starts.take_child_starts()
    child_process_starts.take_commands()


def _line_for(report: str, path: Path) -> str:
    """The snapshot-only section's one line naming ``path``."""
    (line,) = [line for line in report.splitlines() if f"  {path}  (" in line and "(while " not in line]
    return line


def test_a_shell_child_writing_a_guarded_folder_is_named_its_one_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "operator-state"
    (folder / "script").mkdir(parents=True)
    file = folder / "script" / "by-shell"
    file.write_text("before", encoding="utf-8")
    live_state_writes.begin_session()
    _quiet(monkeypatch)
    try:
        before = guard.snapshot((str(folder),))
        subprocess.run(["bash", "-c", "echo leak > by-shell"], cwd=folder / "script", check=True)
        guard.judge(_this_test(), before, guard.snapshot((str(folder),)), (_this_test(), _OTHER))
        report = live_state_writes.render()
    finally:
        live_state_writes.begin_session()
    line = _line_for(report, file)
    assert f"(writer: {_this_test()})" in line, report
    assert "suspects:" not in line, report
