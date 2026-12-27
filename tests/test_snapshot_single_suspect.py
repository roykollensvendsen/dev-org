"""A snapshot-only change with one non-Python starter names it as the writer (DEL-R38, issue #5050).

One test starts ``sh`` to write into a guarded folder while another runs only
Python: the report says ``written by <test> (child: sh)``. With two tests that
start ``sh``, both stay listed as suspects.
"""

from __future__ import annotations

import subprocess
import time
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import child_process_starts
import git_runs
import live_state_writes

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_SHELL = "suite/test_shell.py::test_writes_through_a_shell"
_PYTHON = "suite/test_python.py::test_runs_only_python"
_OTHER_SHELL = "suite/test_other.py::test_also_runs_a_shell"


def _shell_as(test: str, script: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run ``script`` in a shell child started under ``test``'s name, then end that test."""
    monkeypatch.setenv(child_process_starts.CURRENT_TEST_ENV, test)
    subprocess.run(["sh", "-c", script], check=True)
    child_process_starts.finish(test)


def _fresh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, dict[str, guard.Stamp]]:
    """A throwaway copy of the folders, no child of another worker, and no earlier start.

    The programs other tests' Python children note in this worker's start file
    are left out too: one may land while this test runs (issue #5225).
    """
    monkeypatch.setattr(guard, "live_child_tests", tuple)
    monkeypatch.setattr(child_process_starts, "take_child_starts", tuple)
    git_runs.take()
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


def test_a_start_left_by_another_tests_child_is_no_second_suspect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Python child of an earlier test in the same worker notes ``git`` mid-test (issue #5225).

    The start lands in this worker's start file while this test runs, as one
    from ``tests/test_quality_hotspots.py`` did on CI; it must not make the
    shell's write ambiguous.
    """
    stand_in, before = _fresh(tmp_path, monkeypatch)
    with child_process_starts.START_FILE.open("a", encoding="utf-8") as handle:
        handle.write("tests/test_earlier.py::test_left_a_child\tgit\n")
    _shell_as(_SHELL, f"echo leak > '{stand_in}/leaked'", monkeypatch)
    line = _report_line(_SHELL, stand_in, before)
    assert f"(written by {_SHELL} (child: sh))" in line, line
