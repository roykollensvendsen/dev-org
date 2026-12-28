"""The folder snapshot names a change's test by the name its live child carries (DEL-R38, issue #5128).

Every child a test starts inherits the test's name in its environment. When
the snapshot finds a change and exactly one live child carries a name, the
session report names that test as the writer; with none, it keeps the suspects.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import time
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import child_process_starts
import live_state_writes

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    import pytest

_WRITER = "suite/test_writer.py::test_leaves_a_child_writing"
_OTHER = "suite/test_other.py::test_runs_beside_it"


def test_a_child_inherits_the_name_of_the_test_that_started_it(request: pytest.FixtureRequest) -> None:
    shown = subprocess.run(
        ["sh", "-c", f'printf %s "${child_process_starts.CURRENT_TEST_ENV}"'],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert shown.stdout == request.node.nodeid


def _fresh(tmp_path: Path) -> tuple[Path, dict[str, guard.Stamp]]:
    """A throwaway copy of the folders, and no start noted before it."""
    child_process_starts.take()
    child_process_starts.take_commands()
    stand_in = tmp_path / "operator-state"
    stand_in.mkdir()
    return stand_in, guard.snapshot((str(stand_in),))


def _report_line(stand_in: Path, before: dict[str, guard.Stamp]) -> str:
    """The session report's line for the leaked file, after judging the stand-in folder."""
    after = guard.snapshot((str(stand_in),))
    live_state_writes.begin_session()
    try:
        guard.judge(_OTHER, before, after, (_OTHER,))
        report = live_state_writes.render()
    finally:
        live_state_writes.begin_session()
    return next(line for line in report.splitlines() if "leaked" in line and line.startswith("  - "))


@contextlib.contextmanager
def _live_writer(stand_in: Path) -> Iterator[subprocess.Popen[bytes]]:
    """A shell child stamped with ``_WRITER`` that writes the leak and stays alive.

    The shell ``exec``s its sleep, so ending the child ends the sleep: dash,
    CI's ``sh``, forks it otherwise and leaves it running (issue #5378).
    """
    leak = stand_in / "leaked"
    env = {**os.environ, child_process_starts.CURRENT_TEST_ENV: _WRITER}
    child = subprocess.Popen(["sh", "-c", f"echo leak > '{leak}'; exec sleep 30"], env=env)
    try:
        deadline = time.monotonic() + 10
        while not leak.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        # Forget the start, as for a child a Python grandchild started: only its stamp names it.
        child_process_starts.take()
        yield child
    finally:
        child.terminate()
        child.wait(timeout=10)


def test_one_live_stamped_child_is_named_as_the_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stand_in, before = _fresh(tmp_path)
    real = guard.live_child_tests
    # Other workers' children may be alive too; keep only the one this test started.
    monkeypatch.setattr(guard, "live_child_tests", lambda: tuple(t for t in real() if t == _WRITER))
    with _live_writer(stand_in):
        line = _report_line(stand_in, before)
    assert f"wrote: {_WRITER}" in line, line
    assert "suspects:" not in line, line


def test_without_a_live_stamped_child_the_suspects_stay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stand_in, before = _fresh(tmp_path)
    monkeypatch.setattr(guard, "live_child_tests", tuple)
    (stand_in / "leaked").write_text("leak\n", encoding="utf-8")
    line = _report_line(stand_in, before)
    assert f"suspects: {_OTHER}" in line, line
    assert "wrote:" not in line, line
