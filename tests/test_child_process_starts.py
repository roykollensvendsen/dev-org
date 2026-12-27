"""The suite names the tests that started a non-Python child (DEL-R38, issue #4990)."""

from __future__ import annotations

import subprocess
import sys
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import child_process_starts
import live_state_writes

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _own_starts(test: str) -> list[child_process_starts.Start]:
    """The starts noted for one test."""
    return [start for start in child_process_starts.starts() if start.test == test]


def test_a_shell_child_is_noted_with_its_test_program_and_time(request: pytest.FixtureRequest) -> None:
    test = request.node.nodeid
    child_process_starts.take()
    subprocess.run(["sh", "-c", "true"], check=True)
    noted = _own_starts(test)
    assert [start.program for start in noted] == ["sh"]
    assert noted[0].at > 0


def test_a_python_child_is_not_noted(request: pytest.FixtureRequest) -> None:
    test = request.node.nodeid
    child_process_starts.take()
    subprocess.run([sys.executable, "-c", "pass"], check=True)
    assert _own_starts(test) == []


def test_a_clean_snapshot_clears_the_starts() -> None:
    subprocess.run(["sh", "-c", "true"], check=True)
    assert child_process_starts.take() == (
        "tests/test_child_process_starts.py::test_a_clean_snapshot_clears_the_starts (sh)",
    )
    assert child_process_starts.starts() == []


def test_a_shell_child_that_wrote_and_exited_is_named_as_the_suspect(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    test = request.node.nodeid
    stand_in = tmp_path / "operator-state"
    stand_in.mkdir()
    child_process_starts.take()
    before = guard.snapshot((str(stand_in),))
    subprocess.run(["sh", "-c", f"echo leak > '{stand_in}/settings.toml'"], check=True)
    after = guard.snapshot((str(stand_in),))
    live_state_writes.begin_session()
    try:
        found, text = guard.judge(test, before, after, ())
        report = live_state_writes.render()
    finally:
        live_state_writes.begin_session()
    assert found
    assert f"{test} (sh)" in text
    assert f"started a non-Python child: {test} (sh)" in report
