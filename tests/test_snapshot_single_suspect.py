"""A snapshot-only change with one non-Python starter names it as the writer (DEL-R38, issue #5050).

One test starts ``sh`` to write into a guarded folder while another runs only
Python: the report says ``written by <test> (child: sh)``. With two tests that
start ``sh``, both stay listed as suspects. A start another test's child notes
in the worker's start file meanwhile changes neither (issue #5225).
"""

from __future__ import annotations

import subprocess
import time
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import child_process_starts
import live_state_writes

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_SHELL = "suite/test_shell.py::test_writes_through_a_shell"
_PYTHON = "suite/test_python.py::test_runs_only_python"
_OTHER_SHELL = "suite/test_other.py::test_also_runs_a_shell"
_STRAY = "suite/test_elsewhere.py::test_whose_child_runs_git"

#: The worker's own start file, which every Python child of this worker writes to.
_WORKER_START_FILE = child_process_starts.START_FILE


def _shell_as(test: str, script: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run ``script`` in a shell child started under ``test``'s name, then end that test."""
    monkeypatch.setenv(child_process_starts.CURRENT_TEST_ENV, test)
    # Without the shell run log, so only the child's start can name it (issue #5444).
    monkeypatch.delenv("DEVORG_SHELL_SHIM_LOG", raising=False)
    subprocess.run(["sh", "-c", script], check=True)
    child_process_starts.finish(test)


def _fresh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, dict[str, guard.Stamp]]:
    """A throwaway copy of the folders, no child of another worker, and no earlier start.

    The worker's start file is swapped for an empty one of the test's own, so a
    start another test's child writes there meanwhile is no suspect (issue #5225).
    """
    monkeypatch.setattr(guard, "live_child_tests", tuple)
    monkeypatch.setattr(child_process_starts, "START_FILE", tmp_path / "child-starts.tsv")
    child_process_starts.take()
    child_process_starts.take_commands()
    stand_in = tmp_path / "operator-state"
    stand_in.mkdir()
    return stand_in, guard.snapshot((str(stand_in),))


def _report_line(test: str, stand_in: Path, before: dict[str, guard.Stamp]) -> str:
    """The session report's line for the leaked file, after judging the stand-in folder."""
    after = guard.snapshot((str(stand_in),))
    live_state_writes.begin_session()
    try:
        guard.judge(test, before, after, (test, _PYTHON))
        report = live_state_writes.render()
    finally:
        live_state_writes.begin_session()
    return next(line for line in report.splitlines() if "leaked" in line and line.startswith("  - "))


def test_one_shell_starter_is_named_as_the_writer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stand_in, before = _fresh(tmp_path, monkeypatch)
    _shell_as(_SHELL, f"echo leak > '{stand_in}/leaked'", monkeypatch)
    line = _report_line(_SHELL, stand_in, before)
    assert f"(written by {_SHELL} (child: sh))" in line, line
    assert "suspects:" not in line, line


def test_two_shell_starters_both_stay_suspects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stand_in, before = _fresh(tmp_path, monkeypatch)
    _shell_as(_OTHER_SHELL, "true", monkeypatch)
    time.sleep(0.3)
    _shell_as(_SHELL, f"echo leak > '{stand_in}/leaked'", monkeypatch)
    line = _report_line(_SHELL, stand_in, before)
    assert "written by" not in line, line
    assert _OTHER_SHELL in line, line
    assert _SHELL in line, line


def test_a_start_another_tests_child_notes_meanwhile_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stand_in, before = _fresh(tmp_path, monkeypatch)
    with _WORKER_START_FILE.open("a", encoding="utf-8") as handle:
        handle.write(f"{_STRAY}\tgit\n")
    _shell_as(_SHELL, f"echo leak > '{stand_in}/leaked'", monkeypatch)
    line = _report_line(_SHELL, stand_in, before)
    assert f"(written by {_SHELL} (child: sh))" in line, line
    assert _STRAY not in line, line
