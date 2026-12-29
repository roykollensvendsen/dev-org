"""The two tests that once left a child running now end it themselves (issue #5421).

The folder snapshot test left a ``sleep`` behind its shell, and the attach
case of the GitHub-down test left a tmux server. Both run here in a child
pytest; once it has exited, no process carries the mark that child gave the
processes it started (``_process_guard.MARK``).
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

import _nested_run
import _process_guard
from _child_process_guard import command_line

_LEAKERS = (
    "tests/test_folder_snapshot.py::test_one_live_stamped_child_is_named_as_the_writer",
    "tests/test_no_traceback.py::test_a_command_that_cannot_reach_github_says_so_in_three_lines_and_exits_3[attach]",
)

#: How long an ended process may take to leave the process table.
_GRACE_S = 5.0


def _environ(pid: str) -> list[bytes]:
    try:
        return (pathlib.Path("/proc") / pid / "environ").read_bytes().split(b"\0")
    except OSError:
        return []


def _carrying(prefix: bytes) -> list[str]:
    """The process ids whose environment has an entry starting with ``prefix``."""
    pids = [entry.name for entry in pathlib.Path("/proc").iterdir() if entry.name.isdigit()]
    return [pid for pid in pids if any(entry.startswith(prefix) for entry in _environ(pid))]


def _still_marked(child_pid: int) -> list[str]:
    """The processes still carrying the mark of pytest ``child_pid``, after a grace."""
    prefix = f"{_process_guard.MARK}={child_pid}-".encode()
    deadline = time.monotonic() + _GRACE_S
    found = _carrying(prefix)
    while found and time.monotonic() < deadline:
        time.sleep(0.05)
        found = _carrying(prefix)
    return found


def _child_env(tmp_path: pathlib.Path, short_temp: str) -> dict[str, str]:
    """The child's environment; a short temp folder keeps tmux's socket path within its limit."""
    env = _nested_run.plain_env(_nested_run.isolated_env(tmp_path))
    env["TMPDIR"] = short_temp
    return env


def _run_leakers(tmp_path: pathlib.Path, short_temp: str) -> tuple[int, str, list[str]]:
    """Run both tests in a child pytest; its exit code, its output, and what it left marked."""
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:randomly"]
    # Inside the child's own temporary folder, so a stand-in tmux a test writes
    # there counts as that test's own (TMUX-R27, issue #5764).
    command += [f"--basetemp={pathlib.Path(short_temp) / 'child-temp'}", *_LEAKERS]
    child = subprocess.Popen(
        command,
        cwd=_nested_run.ROOT,
        env=_child_env(tmp_path, short_temp),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    output, _ = child.communicate(timeout=300)
    return child.returncode, output, _still_marked(child.pid)


def test_the_former_leakers_leave_no_marked_process_behind(tmp_path: pathlib.Path) -> None:
    short_temp = tempfile.mkdtemp(prefix="leak-", dir="/tmp")
    try:
        code, output, left = _run_leakers(tmp_path, short_temp)
    finally:
        shutil.rmtree(short_temp, ignore_errors=True)
    assert code == 0, output
    assert "2 passed" in output, output
    assert not left, f"still running with the child's mark: {[command_line(int(pid)) for pid in left]}"
