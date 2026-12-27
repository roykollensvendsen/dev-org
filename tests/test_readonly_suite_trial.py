"""Tests for scripts/readonly_suite_trial.py: a refused write names its test and program (issue #5086)."""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import readonly_suite_trial as trial

SCRIPTS = pathlib.Path(trial.__file__).parent

CHILD_TEST = """
import subprocess


def test_shell_child_writes():
    subprocess.run(["sh", "-c", "echo leak > {target}"], check=False)
"""

needs_sandbox = pytest.mark.skipif(not trial.sandbox_available(), reason="bwrap or strace is not here")


def _stand_ins(tmp_path: pathlib.Path) -> tuple[pathlib.Path, dict[str, str]]:
    """Temporary state and config folders, and an environment that names them."""
    state, config = tmp_path / "state", tmp_path / "config"
    state.mkdir()
    config.mkdir()
    env = dict(os.environ, DEVORG_STATE_DIR=str(state), DEVORG_CONFIG_DIR=str(config))
    return state, env


@needs_sandbox
def test_a_shell_childs_refused_write_names_its_test_and_sh(tmp_path):
    state, env = _stand_ins(tmp_path)
    selection = tmp_path / "selection"
    selection.mkdir()
    (selection / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    target = state / "leak.txt"
    (selection / "test_child.py").write_text(CHILD_TEST.format(target=target), encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(SCRIPTS / "readonly_suite_trial.py"), "test_child.py", "-q"],
        cwd=selection,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    lines = done.stdout.strip().splitlines()
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"refused: test_child.py::test_shell_child_writes  sh  {target}" in lines
    assert lines[-1] == "refused writes: 1"
    assert not target.exists()


def test_without_the_sandbox_it_says_so_and_exits_3(monkeypatch, capsys):
    monkeypatch.setattr(trial.shutil, "which", lambda _name: None)
    assert trial.main(["tests/"]) == trial.NO_SANDBOX
    assert capsys.readouterr().out.splitlines()[-1] == "mount sandbox not available"


def test_a_child_inherits_its_parents_test_until_it_runs_a_program():
    log = [
        '10  openat(AT_FDCWD, "/.devorg-readonly-trial/t.py::a", O_RDONLY) = -1 ENOENT (No such file)',
        '10  execve("/usr/bin/python3", ["python3"], 0x0) = 0',
        "10  clone(child_stack=NULL, flags=SIGCHLD <unfinished ...>",
        "10  <... clone resumed>) = 11",
        '11  execve("/bin/sh", ["sh"], 0x0) = 0',
        '11  openat(AT_FDCWD, "/s/leak", O_WRONLY|O_CREAT, 0666) = -1 EROFS (Read-only file system)',
    ]
    assert trial.Trace().read(log) == [trial.Refusal("t.py::a", "sh", "/s/leak")]


def test_the_checkout_stays_writable_inside_a_read_only_folder(tmp_path):
    words = trial.bwrap_command([tmp_path], tmp_path / "work")
    assert words[-3:] == ["--bind", str(tmp_path / "work"), str(tmp_path / "work")]
