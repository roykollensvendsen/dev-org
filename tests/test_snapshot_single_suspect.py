"""A snapshot-only change with one non-Python starter names its writer (DEL-R38, issue #5050)."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import child_process_starts
import live_state_writes

if TYPE_CHECKING:
    from pathlib import Path

_SHELL = "tests/test_inner.py::test_shell_writer"
_OTHER_SHELL = "tests/test_inner.py::test_other_shell"
_PYTHON = "tests/test_inner.py::test_python_only"


def _as_test(test: str, command: list[str]) -> None:
    """Run a command as the inner test ``test`` would, with its id set for the audit hook."""
    old = os.environ.get(child_process_starts.CURRENT_TEST_ENV)
    os.environ[child_process_starts.CURRENT_TEST_ENV] = test
    try:
        subprocess.run(command, check=True)
    finally:
        if old is None:
            os.environ.pop(child_process_starts.CURRENT_TEST_ENV, None)
        else:
            os.environ[child_process_starts.CURRENT_TEST_ENV] = old


def _report(folder: Path, runs: list[tuple[str, list[str]]]) -> str:
    """Run the inner tests between two snapshots of ``folder``, and render the report."""
    child_process_starts.take()
    child_process_starts.take_child_starts()
    before = guard.snapshot((str(folder),))
    for test, command in runs:
        _as_test(test, command)
    after = guard.snapshot((str(folder),))
    live_state_writes.begin_session()
    try:
        found, _ = guard.judge(_SHELL, before, after, ())
        assert found
        return live_state_writes.render()
    finally:
        live_state_writes.begin_session()


def test_one_shell_starter_is_named_as_the_writer(tmp_path: Path) -> None:
    folder = tmp_path / "operator-state"
    folder.mkdir()
    runs = [
        (_SHELL, ["sh", "-c", f"echo leak > '{folder}/settings.toml'"]),
        (_PYTHON, [sys.executable, "-c", "pass"]),
    ]
    report = _report(folder, runs)
    assert f"written by {_SHELL} (child: sh)" in report
    assert "(suspects:" not in report


def test_two_shell_starters_both_stay_suspects(tmp_path: Path) -> None:
    folder = tmp_path / "operator-state"
    folder.mkdir()
    runs = [
        (_SHELL, ["sh", "-c", f"echo leak > '{folder}/settings.toml'"]),
        (_OTHER_SHELL, ["sh", "-c", "true"]),
    ]
    report = _report(folder, runs)
    assert "written by" not in report
    assert "(suspects: " in report
    assert f"started a non-Python child: {_OTHER_SHELL} (sh), {_SHELL} (sh)" in report
