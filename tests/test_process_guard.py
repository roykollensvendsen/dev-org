"""A test may signal only the processes it started itself (issue #4967)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys

import _process_guard
import pytest

SLEEPER = [sys.executable, "-c", "import time; time.sleep(30)"]


def test_a_signal_to_a_process_outside_the_test_is_refused() -> None:
    outside = os.getppid()
    with pytest.raises(PermissionError, match=rf"test_process_guard.*signal 15 to pid {outside}"):
        os.kill(outside, signal.SIGTERM)
    os.kill(outside, 0)


def test_a_signal_to_the_tests_own_child_is_delivered() -> None:
    child = subprocess.Popen(SLEEPER)
    os.kill(child.pid, signal.SIGTERM)
    assert child.wait(timeout=10) == -signal.SIGTERM


def test_a_signal_to_a_process_group_the_test_made_is_delivered() -> None:
    child = subprocess.Popen(SLEEPER, start_new_session=True)
    os.killpg(child.pid, signal.SIGTERM)
    assert child.wait(timeout=10) == -signal.SIGTERM


def test_a_signal_to_a_foreign_process_group_is_refused() -> None:
    assert not _process_guard.group_is_ours(os.getpgid(os.getppid()))
