"""A live-folder change names the tests whose children were alive as suspects (issue #4914)."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import live_state_writes

if TYPE_CHECKING:
    from pathlib import Path

_OWN = "tests/test_a.py::test_own"
_OTHER = "tests/test_b.py::test_other_writer"

#: A child that writes one file, says so, and stays alive until its input closes.
_WRITER = (
    "import pathlib, sys; pathlib.Path(sys.argv[1]).write_text('{}'); "
    "print('ready', flush=True); sys.stdin.read()"
)


def _render_and_reset() -> str:
    report = live_state_writes.render()
    live_state_writes.begin_session()
    return report


def test_a_child_carrying_another_tests_id_is_named_as_suspect(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir()
    before = guard.snapshot((str(state),))
    env = {**os.environ, guard.CHILD_TEST_ENV: _OTHER}
    command = [sys.executable, "-c", _WRITER, str(state / "written.json")]
    pipe = subprocess.PIPE
    with subprocess.Popen(command, env=env, text=True, stdin=pipe, stdout=pipe) as child:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == "ready"
        after = guard.snapshot((str(state),))
        suspects = guard.live_child_tests()
        live_state_writes.begin_session()
        guard.report_changes(_OWN, before, after, (_OWN,), suspects)
        child.communicate("")
    report = _render_and_reset()
    assert _OTHER in suspects
    assert "written.json" in report
    assert f"while {_OWN} ran" in report
    assert "suspect, a child of it was alive: " in report
    assert _OTHER in report
    assert str(state) in report
    assert all(not path.startswith(folder) for folder in guard.FOLDERS for path in after)


def test_no_live_child_says_no_suspect_found(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    (proc / "123").mkdir(parents=True)
    (proc / "123" / "environ").write_bytes(b"HOME=/home/someone\0PATH=/bin\0")
    assert guard.live_child_tests(proc) == ()
    state = tmp_path / "state"
    state.mkdir()
    before = guard.snapshot((str(state),))
    (state / "written.json").write_text("{}", encoding="utf-8")
    after = guard.snapshot((str(state),))
    live_state_writes.begin_session()
    guard.report_changes(_OWN, before, after, (_OWN,), guard.live_child_tests(proc))
    report = _render_and_reset()
    assert "written.json" in report
    assert "(no suspect found)" in report


def test_the_scan_reads_the_id_from_a_process_environment(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    for pid, test in (("10", _OTHER), ("11", _OWN), ("12", _OTHER)):
        (proc / pid).mkdir(parents=True)
        (proc / pid / "environ").write_bytes(f"A=b\0{guard.CHILD_TEST_ENV}={test}\0".encode())
    (proc / "self").mkdir()
    assert guard.live_child_tests(proc) == tuple(sorted({_OTHER, _OWN}))
