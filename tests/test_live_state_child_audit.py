"""A Python child of a test is watched for writes to dev-org folders (issue #4894)."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING

import child_writes
import live_state_writes

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _run_child(tmp_path: Path, watched: Path, target: Path) -> tuple[Path, int]:
    """Start a Python child that writes ``target`` while ``watched`` is the guarded folder."""
    report = tmp_path / "writes.tsv"
    env = {**os.environ, **child_writes.child_env(report, (str(watched.resolve()),))}
    code = f"open({str(target)!r}, 'w').write('x')"
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, check=False)
    return report, done.returncode


def test_a_child_writing_a_dev_org_folder_fails_naming_its_command_and_path(tmp_path: Path) -> None:
    watched = tmp_path / "dev-org"
    watched.mkdir()
    target = watched / "loop-stop"
    report, code = _run_child(tmp_path, watched, target)
    assert code != 0
    assert not target.exists()
    found = child_writes.take(report)
    assert len(found) == 1
    assert str(target.resolve()) in found[0]
    assert "-c open(" in found[0]


def test_a_child_writing_only_its_temporary_folder_leaves_no_report(tmp_path: Path) -> None:
    watched = tmp_path / "dev-org"
    watched.mkdir()
    target = tmp_path / "scratch.txt"
    report, code = _run_child(tmp_path, watched, target)
    assert code == 0
    assert target.read_text() == "x"
    assert not report.exists()
    assert child_writes.take(report) == []


def test_the_session_report_lists_a_child_write_with_its_test(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live_state_writes, "_RECORDS", [])
    live_state_writes.set_current_test("tests/x.py::writes")
    live_state_writes.record("open", "/home/op/.config/dev-org/in-process")
    watched = tmp_path / "dev-org"
    watched.mkdir()
    report, _ = _run_child(tmp_path, watched, watched / "keys")
    child_writes.take(report)
    text = live_state_writes.render()
    assert "in-process" in text
    assert "by child `" in text
    assert text.count("(while tests/x.py::writes ran)") == 2
