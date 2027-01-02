"""A program a test's Python child starts is named by the folder snapshot (DEL-R38, issue #5023).

The suite's audit hook lives in the test process, so it never sees what a
Python child starts in turn. The child's start-up hook notes each such start
in a file in the session's temporary folder, and the folder guard reads it
back when a change only the snapshot saw needs a suspect.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import child_process_starts
import live_state_writes

if TYPE_CHECKING:
    import pytest


def _python_child_runs(command: str) -> None:
    """Start a Python child that runs ``command`` through a shell."""
    line = f"import subprocess; subprocess.run(['sh', '-c', {command!r}], check=True)"
    subprocess.run([sys.executable, "-c", line], check=True)


def _within(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder + os.sep)


def test_a_python_child_notes_the_shell_it_starts(request: pytest.FixtureRequest) -> None:
    start_file = Path(os.environ[child_process_starts.STARTS_ENV])
    assert start_file == child_process_starts.START_FILE
    assert _within(os.path.realpath(start_file), os.path.realpath(tempfile.gettempdir()))
    assert not any(_within(os.path.realpath(start_file), folder) for folder in guard.live_folders())
    child_process_starts.take_child_starts()
    _python_child_runs("true")
    taken = child_process_starts.take_child_starts()
    assert f"{request.node.nodeid} (sh, started by a child)" in taken
    assert child_process_starts.take_child_starts() == ()


def _judge_report(test: str, stand_in: Path, command: str | None) -> tuple[str, str]:
    """Run ``command`` (if any) in a Python child's shell around two snapshots of ``stand_in``."""
    child_process_starts.take()
    child_process_starts.take_child_starts()
    before = guard.snapshot((str(stand_in),))
    if command:
        _python_child_runs(command)
    (stand_in / "settings.toml").write_text("leak\n", encoding="utf-8")
    after = guard.snapshot((str(stand_in),))
    live_state_writes.begin_session()
    try:
        _found, text = guard.judge(test, before, after, ())
        return text, live_state_writes.render()
    finally:
        live_state_writes.begin_session()


def test_a_snapshot_change_names_the_grandchild(tmp_path: Path, request: pytest.FixtureRequest) -> None:
    test = request.node.nodeid
    stand_in = tmp_path / "operator-state"
    stand_in.mkdir()
    text, report = _judge_report(test, stand_in, f"echo leak > '{stand_in}/written-by-grandchild'")
    named = f"{test} (sh, started by a child)"
    assert named in text
    changes = [line for line in report.splitlines() if line.startswith("  - ")]
    change = next(line for line in changes if "written-by-grandchild" in line)
    assert named in change


def test_no_grandchild_leaves_no_start_file(tmp_path: Path, request: pytest.FixtureRequest) -> None:
    stand_in = tmp_path / "operator-state"
    stand_in.mkdir()
    text, report = _judge_report(request.node.nodeid, stand_in, None)
    assert "started by a child" not in text
    assert "started by a child" not in report
    assert "started a non-Python child" not in report
    start_file = tmp_path / "starts.tsv"
    start_file.write_text("a test\tsh\n", encoding="utf-8")
    child_process_starts.end_session(start_file)
    assert not start_file.exists()
    child_process_starts.end_session(start_file)
