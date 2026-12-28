"""A test that leaves a child process running fails, and the child is ended (issue #4986)."""

from __future__ import annotations

import os
import re
import subprocess as sp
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
