"""A test that leaves a child process running fails, and the child is ended (issue #4986)."""

from __future__ import annotations

import os
import re
import signal
import subprocess as sp
import time
from pathlib import Path
from typing import TYPE_CHECKING

import _child_process_guard as guard

if TYPE_CHECKING:
    import pytest

_LEAVES_SLEEP = """
import subprocess

def test_leaves_a_sleep():
    subprocess.Popen(["sleep", "30"])
"""

_WAITS_FOR_CHILD = """
import subprocess

def test_waits_for_its_child():
    subprocess.Popen(["true"]).wait()
"""


#: A stand-in tmux server: a sleep whose command line names tmux, as a real server's does.
_LEAVES_TMUX = """
import subprocess

def test_leaves_a_tmux_server():
    subprocess.Popen(["bash", "-c", "exec -a tmux sleep 30"])
"""


def _alive(pid: int) -> bool:
    """Whether ``pid`` runs; a zombie of the in-process run counts as ended."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except OSError:
        return False
    return state not in ("Z", "X")


def test_a_background_sleep_fails_the_test_and_is_ended(pytester: pytest.Pytester) -> None:
    """AC1-AC3: the guard names the test and the command line, and ends only that sleep."""
    pytester.makepyfile(test_leaves=_LEAVES_SLEEP)
    result = pytester.runpytest_inprocess("-p", "_child_process_guard", "-p", "no:cacheprovider")
    result.assert_outcomes(passed=1, errors=1)
    result.stdout.fnmatch_lines(["*test_leaves_a_sleep left 1 child process(es) running*pid *: sleep 30*"])
    # Only the pid the guard named: other sessions on the machine may run a sleep too.
    named = re.search(r"running, now ended: pid (\d+): sleep 30", result.stdout.str())
    assert named, result.stdout.str()
    assert not _alive(int(named.group(1)))


def test_a_tmux_leftover_fails_the_test_without_a_signal(pytester: pytest.Pytester) -> None:
    """Issue #5378: a tmux process left running is reported, and it still runs afterwards."""
    pytester.makepyfile(test_tmux=_LEAVES_TMUX)
    result = pytester.runpytest_inprocess("-p", "_child_process_guard", "-p", "no:cacheprovider")
    result.assert_outcomes(passed=1, errors=1)
    named = re.search(r"pid (\d+): tmux 30", result.stdout.str())
    assert named, result.stdout.str()
    pid = int(named.group(1))
    try:
        assert "never signalled" in result.stdout.str()
        assert _alive(pid)
    finally:
        # SIGTERM: the suite's tmux guard refuses only a SIGKILL of a tmux process.
        os.kill(pid, signal.SIGTERM)
        _wait_gone(pid)


def test_podman_pause_process_is_not_a_leftover() -> None:
    """Issue #5378: podman keeps ``catatonit -P`` per user on purpose, so it is never counted."""
    assert guard.is_podman_pause("catatonit -P")
    assert guard.is_podman_pause("/usr/libexec/podman/catatonit -P")
    assert not guard.is_podman_pause("catatonit -- sleep 30")
    assert guard.is_tmux("tmux new-session -d -s devorg")
    assert not guard.is_tmux("sleep 30")


def _wait_gone(pid: int) -> None:
    deadline = time.monotonic() + 5
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)


def test_a_test_whose_child_has_exited_passes(pytester: pytest.Pytester) -> None:
    """AC3: a child that ended before the test returned leaves nothing to report."""
    pytester.makepyfile(test_waits=_WAITS_FOR_CHILD)
    result = pytester.runpytest_inprocess("-p", "_child_process_guard", "-p", "no:cacheprovider")
    result.assert_outcomes(passed=1)


def test_a_process_running_before_the_test_is_not_reported() -> None:
    """AC2: a process that was already alive is not the test's leftover, so it is never ended."""
    child = sp.Popen(["sleep", "30"])
    try:
        before = guard.process_ids()
        assert guard.left_running(before) == {}
        assert child.poll() is None
    finally:
        child.kill()
        child.wait()


def test_only_the_workers_own_processes_count() -> None:
    """AC2: the parent of the worker was not started by it, so the guard never signals it."""
    assert not guard.started_by_worker(os.getppid())
    assert not guard.started_by_worker(os.getpid())
