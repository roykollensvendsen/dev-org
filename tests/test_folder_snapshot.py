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
import git_runs
import live_state_writes
from _child_process_guard import end_process_group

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
    """A throwaway copy of the folders, and no start or wrapped run noted before it."""
    child_process_starts.take()
    child_process_starts.take_commands()
    git_runs.take()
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

    The shell runs in a session of its own, and the whole group is ended, so
    the sleep never outlives the test even where ``sh`` forks it instead of
    ``exec``ing it (issue #5378, issue #5421). It works in ``/`` with ``/`` as
    its home, so the shell run log, which names a run's test for changes under
    its folder or home, leaves the leak to the stamp (issue #5568).
    """
    leak = stand_in / "leaked"
    env = {**os.environ, child_process_starts.CURRENT_TEST_ENV: _WRITER, "HOME": "/"}
    command = ["sh", "-c", f"echo leak > '{leak}'; exec sleep 30"]
    child = subprocess.Popen(command, cwd="/", env=env, start_new_session=True)
    try:
        deadline = time.monotonic() + 10
        while not leak.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        # Forget the start, as for a child a Python grandchild started: only its stamp names it.
        child_process_starts.take()
        yield child
    finally:
        end_process_group(child)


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
