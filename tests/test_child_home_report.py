"""A suspect whose child ran with the operator's real home leads the report (DEL-R38, issue #5154).

Most children find a throwaway home through the environment, so a child that
still ran with the real ``HOME`` is the likely writer of a change only the
folder snapshot saw. The session report marks such a suspect ``real home``.
"""

from __future__ import annotations

import os
import subprocess
import time
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import child_process_starts
import live_state_writes
from conftest import OPERATOR_HOME

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_WRITER = "suite/test_shell.py::test_writes_through_a_shell"
_HOMED = "suite/test_homed.py::test_runs_with_the_real_home"
_OTHER = "suite/test_other.py::test_also_runs_a_shell"
_PYTHON = "suite/test_python.py::test_runs_only_python"


def _shell_as(test: str, script: str, monkeypatch: pytest.MonkeyPatch, home: str | None = None) -> None:
    """Run ``script`` in a shell child under ``test``'s name, with ``home`` as its home if given."""
    monkeypatch.setenv(child_process_starts.CURRENT_TEST_ENV, test)
    env = {**os.environ, "HOME": home} if home else None
    subprocess.run(["sh", "-c", script], check=True, env=env)
    child_process_starts.finish(test)
    time.sleep(0.3)


def _fresh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, dict[str, guard.Stamp]]:
    """A throwaway copy of the folders, no child of another worker, and no earlier start."""
    monkeypatch.setattr(guard, "live_child_tests", tuple)
    child_process_starts.take()
    child_process_starts.take_commands()
    child_process_starts.take_real_home()
    stand_in = tmp_path / "operator-state"
    stand_in.mkdir()
    return stand_in, guard.snapshot((str(stand_in),))


def _report_line(stand_in: Path, before: dict[str, guard.Stamp]) -> str:
    """The session report's line for the leaked file, after judging the stand-in folder."""
    after = guard.snapshot((str(stand_in),))
    live_state_writes.begin_session()
    try:
        guard.judge(_WRITER, before, after, (_WRITER, _PYTHON))
        report = live_state_writes.render()
    finally:
        live_state_writes.begin_session()
    return next(line for line in report.splitlines() if "leaked" in line and line.startswith("  - "))


def test_a_suspect_that_ran_a_child_with_the_real_home_is_named_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stand_in, before = _fresh(tmp_path, monkeypatch)
    _shell_as(_HOMED, "true", monkeypatch, home=OPERATOR_HOME)
    _shell_as(_OTHER, "true", monkeypatch, home=OPERATOR_HOME)
    _shell_as(_WRITER, f"echo leak > '{stand_in}/leaked'", monkeypatch)
    line = _report_line(stand_in, before)
    assert f"suspects: {_HOMED} (real home), {_OTHER} (real home), {_PYTHON}" in line, line


def test_one_real_home_suspect_is_named_as_the_writer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stand_in, before = _fresh(tmp_path, monkeypatch)
    _shell_as(_OTHER, "true", monkeypatch)
    _shell_as(_HOMED, "true", monkeypatch, home=OPERATOR_HOME)
    _shell_as(_WRITER, f"echo leak > '{stand_in}/leaked'", monkeypatch)
    line = _report_line(stand_in, before)
    assert f"wrote: {_HOMED} (real home); suspects: {_PYTHON}, {_WRITER}" in line, line


def test_without_a_real_home_suspect_the_report_keeps_its_suspects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stand_in, before = _fresh(tmp_path, monkeypatch)
    _shell_as(_OTHER, "true", monkeypatch)
    _shell_as(_WRITER, f"echo leak > '{stand_in}/leaked'", monkeypatch)
    line = _report_line(stand_in, before)
    assert "real home" not in line, line
    assert f"suspects: {_PYTHON}, {_WRITER}" in line, line
