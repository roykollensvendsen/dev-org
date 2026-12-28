"""The shell wrapper names the test that started each shell run (DEL-R38, issue #5573).

The wrapper in ``child_shim/`` runs the real shell unchanged and logs one line
per run, in the four fields the ``git`` wrapper writes, to the log
``DEVORG_SHELL_SHIM_LOG`` names. Without a writable log it only runs the shell.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import TYPE_CHECKING

import git_runs

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_SCRIPT = 'read line; printf "%s|%s\\n" "$line" "$1"; echo oops >&2; exit 7'
_ARGS = ("-c", _SCRIPT, "name", "first")


def _real_sh() -> str:
    """The shell the wrapper stands in front of."""
    return shutil.which("sh", path=os.defpath) or "/bin/sh"


def _run(shell: str, folder: Path, log: str | None) -> subprocess.CompletedProcess[str]:
    """Run ``_ARGS`` with ``shell`` in ``folder``, logging to ``log`` when it is given."""
    env = {**os.environ, "HOME": str(folder), "DEVORG_REAL_SH": _real_sh()}
    env.pop("DEVORG_SHELL_SHIM_LOG", None)
    if log is not None:
        env["DEVORG_SHELL_SHIM_LOG"] = log
    return subprocess.run(
        [shell, *_ARGS], cwd=folder, env=env, input="hello\n", capture_output=True, text=True, check=False
    )


def _outcome(done: subprocess.CompletedProcess[str]) -> tuple[int, str, str]:
    return done.returncode, done.stdout, done.stderr


def _wrapper() -> str:
    return str(git_runs.SHIM_DIR / "sh")


def _this_test() -> str:
    return os.environ["PYTEST_CURRENT_TEST"].split(" (")[0]


def test_the_wrapper_logs_the_run_and_passes_the_shell_through(tmp_path: Path) -> None:
    log = tmp_path / "shell-runs.log"
    done = _run(_wrapper(), tmp_path, str(log))
    assert _outcome(done) == _outcome(_run(_real_sh(), tmp_path, None)) == (7, "hello|first\n", "oops\n")
    (run,) = git_runs.read(log)
    assert (run.test, run.cwd, run.home) == (_this_test(), str(tmp_path), str(tmp_path))
    assert run.args == " ".join(_ARGS)


def test_without_a_log_the_wrapper_only_runs_the_shell(tmp_path: Path) -> None:
    unwritable = str(tmp_path / "missing-folder" / "shell-runs.log")
    real = _outcome(_run(_real_sh(), tmp_path, None))
    assert _outcome(_run(_wrapper(), tmp_path, None)) == real
    assert _outcome(_run(_wrapper(), tmp_path, unwritable)) == real
    assert not any(tmp_path.iterdir())


def test_take_reads_the_logged_run_back_as_a_run_of_this_test(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "shell-runs.log"
    log.write_text("", encoding="utf-8")
    monkeypatch.setenv("DEVORG_SHELL_SHIM_LOG", str(log))
    git_runs.take()
    _run(_wrapper(), tmp_path, str(log))
    runs = [run for run in git_runs.take() if run.args == " ".join(_ARGS)]
    assert [(run.test, run.cwd) for run in runs] == [(_this_test(), str(tmp_path))]
    assert git_runs.writer(str(tmp_path / "made-by-the-script"), runs) == _this_test()
