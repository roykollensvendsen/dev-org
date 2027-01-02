"""The session report puts a child run with the operator's real home first (DEL-R38, issue #5154)."""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import child_process_starts
import live_state_writes
import pytest

if TYPE_CHECKING:
    from pathlib import Path

#: Two other tests that ran meanwhile, one sorting before any real test id.
_OTHERS = ("tests/a_first.py::test_a", "tests/z_last.py::test_z")


@pytest.fixture(autouse=True)
def no_other_live_child(monkeypatch: pytest.MonkeyPatch) -> None:
    """See no live child of any other test, as the scan of every process could find one meanwhile."""
    monkeypatch.setattr(guard, "live_child_tests", tuple)


def _report_line(tmp_path: Path, test: str, home: str) -> str:
    """The snapshot-only line of a file a shell child with ``home`` removed, judged in the real flow.

    A removed file has no time of change, so no child's lifetime names a writer
    and the report is left with its suspects.
    """
    stand_in = tmp_path / "operator-state"
    stand_in.mkdir()
    settings = stand_in / "settings.toml"
    settings.write_text("kept\n", encoding="utf-8")
    child_process_starts.take()
    before = guard.snapshot((str(stand_in),))
    env = {**os.environ, "HOME": home}
    subprocess.run(["sh", "-c", f"rm '{settings}'"], check=True, env=env)
    after = guard.snapshot((str(stand_in),))
    live_state_writes.begin_session()
    try:
        guard.judge(test, before, after, (test, *_OTHERS))
        report = live_state_writes.render()
    finally:
        live_state_writes.begin_session()
    return next(
        line for line in report.splitlines() if f"removed  {settings}  (" in line and "(while" not in line
    )


def test_a_suspect_that_ran_a_child_with_the_real_home_is_named_first() -> None:
    live_state_writes.begin_session()
    try:
        live_state_writes.record_outside("created", "/state/x", None, ("tests/c.py::c", *_OTHERS))
        live_state_writes.name_real_home(["/state/x"], ("tests/c.py::c", "tests/m.py::m"))
        report = live_state_writes.render()
    finally:
        live_state_writes.begin_session()
    marked = "tests/c.py::c (real home), tests/m.py::m (real home)"
    assert f"suspects: {marked}, {_OTHERS[0]}, {_OTHERS[1]})" in report


@pytest.mark.real_home
def test_one_real_home_suspect_is_named_as_the_writer(tmp_path: Path, request: pytest.FixtureRequest) -> None:
    test = request.node.nodeid
    line = _report_line(tmp_path, test, child_process_starts.OPERATOR_HOME)
    assert f"(writer: {test} (real home); other suspects: {_OTHERS[0]}, {_OTHERS[1]};" in line


def test_without_a_real_home_suspect_the_report_keeps_its_suspects(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    test = request.node.nodeid
    line = _report_line(tmp_path, test, str(tmp_path / "home"))
    assert live_state_writes.REAL_HOME_MARK not in line
    assert f"(suspects: {', '.join(sorted({test, *_OTHERS}))}" in line
