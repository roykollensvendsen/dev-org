"""The shell wrapper logs each ``sh`` and ``bash`` run a test starts (DEL-R38, issue #5444).

The suite puts the wrapper ahead of the real shells on ``PATH``. Each run
writes the test, the working folder and the command to the shell run log,
then runs the real shell with the same arguments, input and exit code.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import git_runs
import pytest

ROOT = Path(__file__).resolve().parent.parent
_SCRIPT = 'printf "%s|" "$0" "$@"; read -r line; echo "in:$line" >&2; exit 7'


def _this_test() -> str:
    return os.environ["PYTEST_CURRENT_TEST"].split(" (")[0]


def _run(program: str, folder: Path, log: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DEVORG_SHELL_SHIM_LOG": str(log)}
    command = [program, "-c", _SCRIPT, "zero", "a\tb", "c"]
    return subprocess.run(
        command, cwd=folder, env=env, input="hello\n", capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize("shell", sorted(git_runs.SHELLS))
def test_the_suites_shell_is_the_wrapper_and_logs_test_folder_and_command(shell: str, tmp_path: Path) -> None:
    log = tmp_path / "shell-runs.log"
    found = subprocess.run([shell, "-c", f"command -v {shell}"], capture_output=True, text=True, check=True)
    _run(shell, tmp_path, log)
    (run,) = git_runs.read(log)
    assert found.stdout.strip() == str(git_runs.SHELL_DIR / shell)
    assert (run.test, run.cwd, run.home) == (_this_test(), str(tmp_path), "")
    assert run.args == f"-c {_SCRIPT} zero a b c"


@pytest.mark.parametrize("shell", sorted(git_runs.SHELLS))
def test_the_wrapper_passes_exit_code_output_and_input_through_unchanged(shell: str, tmp_path: Path) -> None:
    real = os.environ[git_runs.SHELLS[shell]]
    wrapped, direct = _run(shell, tmp_path, tmp_path / "log"), _run(real, tmp_path, tmp_path / "log")
    seen = (wrapped.returncode, wrapped.stdout, wrapped.stderr)
    assert seen == (7, "zero|a\tb|c|", "in:hello\n")
    assert seen == (direct.returncode, direct.stdout, direct.stderr)


@pytest.mark.parametrize("shell", sorted(git_runs.SHELLS))
def test_the_wrapped_shell_keeps_the_bare_name_it_was_started_by(shell: str, tmp_path: Path) -> None:
    """The watch keeper finds a running watch as ``bash scripts/night-watch.sh``; a full path hid it."""
    script = tmp_path / "show.sh"
    script.write_text('tr "\\0" " " </proc/$$/cmdline\n', encoding="utf-8")
    done = subprocess.run([shell, str(script)], capture_output=True, text=True, check=True)
    assert done.stdout == f"{shell} {script} "


def test_a_shell_linked_to_the_wrapper_is_never_taken_as_the_real_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bare ``PATH`` whose ``sh`` links to the wrapper once made it start itself for ever."""
    bare = tmp_path / "bin"
    bare.mkdir()
    (bare / "sh").symlink_to(git_runs.SHELL_DIR / "sh")
    monkeypatch.setenv("PATH", str(bare))
    monkeypatch.delenv("DEVORG_REAL_SH")
    git_runs.install_shells(tmp_path / "log")
    assert "DEVORG_REAL_SH" not in os.environ
    env = {"PATH": str(bare), "DEVORG_REAL_SH": str(bare / "sh")}
    done = subprocess.run(
        [str(bare / "sh"), "-c", "echo ok"], env=env, capture_output=True, text=True, timeout=10, check=False
    )
    assert (done.returncode, done.stdout, done.stderr) == (0, "ok\n", "")


def test_only_the_suite_puts_the_wrapper_on_path() -> None:
    callers = [
        path.relative_to(ROOT).as_posix()
        for folder in ("src", "scripts", "tests")
        for path in (ROOT / folder).rglob("*.py")
        if "git_runs.install_shells(" in path.read_text(encoding="utf-8") and path != Path(__file__).resolve()
    ]
    assert callers == ["tests/conftest.py"], callers
