"""The session report names what a child process wrote (DEL-R38, issue #4849).

The audit hook only sees this process's writes. The folder guard compares the
folders around a test, so it sees a child process's writes too, and adds each
to the same report, marked as found by comparing the folder. These proofs use
a stand-in state folder, never the operator's real one.
"""

from __future__ import annotations

import subprocess
import sys
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import live_state_writes
import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_TEST = "test_x.py::test_starts_a_child"


@pytest.fixture(autouse=True)
def _the_proof_does_not_leak_into_the_suite_s_report() -> Iterator[None]:
    """Start and end each proof on empty records, so the suite's report stays clean."""
    live_state_writes.begin_session()
    yield
    live_state_writes.begin_session()


def test_a_child_process_write_is_named_in_the_report(tmp_path: Path) -> None:
    """A file a child process creates in the stand-in folder is named with its test."""
    state = tmp_path / "state"
    state.mkdir()
    target = state / "loop-stop"
    before = guard.snapshot((str(state),))
    code = f"open({str(target)!r}, 'w').write('stop')"
    subprocess.run([sys.executable, "-c", code], check=True)

    found = guard.report_changes(_TEST, before, guard.snapshot((str(state),)))
    report = live_state_writes.render()

    assert found == [f"created {target}"]
    assert f"created  {target}  (while {_TEST} ran)" in report
    assert "found by comparing the folder" in report


def test_a_write_both_guards_see_is_reported_once(tmp_path: Path) -> None:
    """A path the audit hook recorded is not named again by the folder guard."""
    target = tmp_path / "state" / "loop-stop"
    live_state_writes.set_current_test(_TEST)
    live_state_writes.record("open", str(target))

    live_state_writes.record_outside("created", str(target), _TEST)
    report = live_state_writes.render()

    assert len(live_state_writes.records()) == 1
    assert report.count(str(target)) == 1
    assert "found by comparing the folder" not in report


def test_a_clean_session_still_reports_none(tmp_path: Path) -> None:
    """With no change from either guard, the report ends on the line that none were made."""
    state = tmp_path / "state"
    state.mkdir()
    before = guard.snapshot((str(state),))

    found = guard.report_changes(_TEST, before, guard.snapshot((str(state),)))
    report = live_state_writes.render()

    assert found == []
    assert "No file was created or changed in them while the session ran." in report.splitlines()
