"""No test leaves a tmux server of its own running (issue #5412).

On 28.12 the machine held 488 tmux servers that ``dev-org attach`` and
``dev-org tmux`` had started in tests and nothing had ended.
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
import _tmux_leftovers
import pytest
from _child_process_guard import command_line, is_tmux

_LEAVES_TMUX = """
import subprocess

def test_leaves_a_tmux_server():
    subprocess.run(["tmux", "-S", {socket!r}, "new-session", "-d", "-s", "left"], check=True)
"""

#: The cases that run ``dev-org attach`` and ``dev-org tmux``.
_STARTERS = (
    "tests/test_documented_commands.py::test_a_documented_command_prints_what_the_page_says[dev-org attach]",
    "tests/test_documented_commands.py::test_a_documented_command_prints_what_the_page_says[dev-org tmux0]",
    "tests/test_no_traceback.py::test_no_command_prints_a_traceback_when_github_is_down[attach]",
    "tests/test_no_traceback.py::test_no_command_prints_a_traceback_when_github_is_down[tmux]",
    "tests/test_no_traceback.py::test_a_command_that_cannot_reach_github_says_so_in_three_lines_and_exits_3[attach]",
    "tests/test_no_traceback.py::test_a_command_that_cannot_reach_github_says_so_in_three_lines_and_exits_3[tmux]",
)

_NEEDS_TMUX = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is not installed")


@_NEEDS_TMUX
def test_a_test_that_leaves_its_tmux_server_fails_by_name_and_the_server_is_ended(
    pytester: pytest.Pytester,
) -> None:
    """Issue #5412 AC2: the guard names the test and the socket, and ends the server."""
    # A short path: a unix socket's path may not pass about 100 characters.
    folder = pathlib.Path(tempfile.mkdtemp(prefix="left-", dir="/tmp"))
    socket = folder / "tmux"
    pytester.makepyfile(test_guard_leaves_its_tmux=_LEAVES_TMUX.format(socket=str(socket)))
    plugins = ["-p", "_child_process_guard", "-p", "_tmux_leftovers", "-p", "no:cacheprovider"]
    # The hang guard's backstop needs a real stderr, which the in-process run captures.
    plugins += ["-o", "test_time_limit=0"]
    try:
        result = pytester.runpytest_inprocess(*plugins)
        result.assert_outcomes(passed=1, errors=1)
        named = f"*test_leaves_a_tmux_server left 1 tmux server(s) running: pid * on {socket}*"
        result.stdout.fnmatch_lines([named])
        result.stdout.no_fnmatch_line("*child process(es) running*")
        assert _tmux_leftovers.server_pid(socket) is None
    finally:
        server = _tmux_leftovers.server_pid(socket)
        if server is not None:
            _tmux_leftovers.end_server(socket, server)
        shutil.rmtree(folder, ignore_errors=True)


def _tmux_marked(child_pid: int) -> list[str]:
    """The tmux processes still carrying the mark of pytest ``child_pid``."""
    entry = f"{_process_guard.MARK}={child_pid}-".encode()
    found = []
    for pid in (p.name for p in pathlib.Path("/proc").iterdir() if p.name.isdigit()):
        try:
            environ = (pathlib.Path("/proc") / pid / "environ").read_bytes().split(b"\0")
        except OSError:
            continue
        if any(part.startswith(entry) for part in environ) and is_tmux(command_line(int(pid))):
            found.append(command_line(int(pid)))
    return found


def _run_starters(tmp_path: pathlib.Path, short_temp: str) -> tuple[int, str, list[str]]:
    """Run the starting cases in a child pytest; its code, output, and the tmux it left."""
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:randomly"]
    command += [f"--basetemp={tmp_path / 'child-temp'}", *_STARTERS]
    env = _nested_run.plain_env(_nested_run.isolated_env(tmp_path))
    env["TMPDIR"] = short_temp
    child = subprocess.Popen(
        command, cwd=_nested_run.ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    output, _ = child.communicate(timeout=600)
    deadline = time.monotonic() + 5
    left = _tmux_marked(child.pid)
    while left and time.monotonic() < deadline:
        time.sleep(0.05)
        left = _tmux_marked(child.pid)
    return child.returncode, output, left


@_NEEDS_TMUX
def test_attach_and_tmux_in_the_command_tests_leave_no_tmux_server(tmp_path: pathlib.Path) -> None:
    """Issue #5412 AC1: after those cases have run, no tmux server of theirs is left."""
    short_temp = tempfile.mkdtemp(prefix="nt-", dir="/tmp")
    try:
        code, output, left = _run_starters(tmp_path, short_temp)
    finally:
        shutil.rmtree(short_temp, ignore_errors=True)
    assert code == 0, output
    assert f"{len(_STARTERS)} passed" in output, output
    assert not left, f"tmux still running with the child run's mark: {left}"


def test_two_processes_on_one_socket_count_as_one_left_server() -> None:
    """While tmux forks its server, parent and child hold one socket: one server (issue #5412)."""
    socket = pathlib.Path("left-x/tmux")
    text = _tmux_leftovers.complaint("t.py::test_x", {3867: socket, 3868: socket})
    assert "left 1 tmux server(s) running: pid 3867 on left-x/tmux; pid 3868" in text
