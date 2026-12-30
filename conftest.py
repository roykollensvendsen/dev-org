"""Name a test that hangs, before the CI job's own time limit cancels it (issue #6072).

On 30.12 a CI group printed nothing for 30 minutes and was cancelled, and its
log named no test. This file applies to every test folder of the repository:

- a test phase (setup, call or teardown) that runs longer than the limit is
  interrupted and fails with its own name and the stack of every thread;
- if it still has not stopped a grace period later, the stack is written to
  the real stderr and the process ends, so xdist names the test whose worker
  crashed;
- a SIGTERM, as GitHub sends when it cancels a job, ends the run like Ctrl-C,
  so pytest still prints its summary and the slowest tests.

The limit is five minutes when ``CI`` is set and off elsewhere;
``DEVORG_TEST_TIMEOUT`` (seconds, 0 for off) overrides it either way.
"""

from __future__ import annotations

import faulthandler
import os
import signal
import tempfile
import threading
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

#: The environment variable that sets the limit per test phase, in seconds.
TIMEOUT_ENV = "DEVORG_TEST_TIMEOUT"
#: The limit in CI when the variable is not set: five minutes.
CI_TIMEOUT_S = 300.0
#: How long an interrupted test has to stop before the process is ended.
GRACE_S = 30.0
_INTERRUPT = signal.SIGUSR1


class TestRanTooLong(BaseException):
    """Raised in a test that ran past the limit.

    A BaseException, so a test's own ``except Exception`` cannot swallow it.
    """

    __test__ = False


def timeout_s() -> float:
    """The limit per test phase in seconds, or 0 when there is none."""
    chosen = os.environ.get(TIMEOUT_ENV, "").strip()
    if chosen:
        return float(chosen)
    return CI_TIMEOUT_S if os.environ.get("CI") else 0.0


def all_stacks() -> str:
    """The stack of every live thread, as :mod:`faulthandler` writes it."""
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as out:
        faulthandler.dump_traceback(out, all_threads=True)
        out.seek(0)
        return out.read()


class _Watch:
    """One test phase's watch: interrupt it at the limit, end the process after the grace period."""

    def __init__(self, nodeid: str, limit: float) -> None:
        self.message = ""
        self.nodeid = nodeid
        self.limit = limit
        self._main = threading.main_thread().ident or 0
        self._interrupt = threading.Timer(limit, self._on_limit)
        self._end = threading.Timer(limit + GRACE_S, self._on_grace_over)
        for timer in (self._interrupt, self._end):
            timer.daemon = True

    def start(self) -> None:
        self._interrupt.start()
        self._end.start()

    def stop(self) -> None:
        self._interrupt.cancel()
        self._end.cancel()

    def _on_limit(self) -> None:
        stacks = all_stacks()
        self.message = f"{self.nodeid} ran longer than {self.limit:g} s; every thread's stack:\n{stacks}"
        signal.pthread_kill(self._main, _INTERRUPT)

    def _on_grace_over(self) -> None:
        stacks = all_stacks()
        note = f"\n{self.nodeid} did not stop after its interrupt; ending the process.\n{stacks}\n"
        os.write(2, note.encode())
        os._exit(1)

    def raise_in_test(self, _signum: int, _frame: object) -> None:
        """The signal handler that fails the test in its own thread."""
        raise TestRanTooLong(self.message)


def _watched(item: pytest.Item) -> Iterator[None]:
    """Run one phase of ``item`` under the limit, when there is one and this is the main thread."""
    limit = timeout_s()
    if limit <= 0 or threading.current_thread() is not threading.main_thread():
        yield
        return
    watch = _Watch(item.nodeid, limit)
    previous = signal.signal(_INTERRUPT, watch.raise_in_test)
    watch.start()
    try:
        yield
    finally:
        watch.stop()
        signal.signal(_INTERRUPT, previous)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_setup(item: pytest.Item) -> Iterator[None]:
    """Watch a test's fixtures being set up."""
    yield from _watched(item)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item) -> Iterator[None]:
    """Watch the test itself."""
    yield from _watched(item)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item: pytest.Item) -> Iterator[None]:
    """Watch a test's fixtures being torn down."""
    yield from _watched(item)


def _stop_like_ctrl_c(_signum: int, _frame: object) -> None:
    raise KeyboardInterrupt


def pytest_configure() -> None:
    """Let a SIGTERM end the run with its summary, unless something else already handles it."""
    if threading.current_thread() is not threading.main_thread():
        return
    if signal.getsignal(signal.SIGTERM) is signal.SIG_DFL:
        signal.signal(signal.SIGTERM, _stop_like_ctrl_c)
