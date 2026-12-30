"""Name a test that hangs, and the slowest tests, before CI's time limit (issue #6072).

On 30.12 one CI group printed nothing for 30 minutes and was cancelled, and
its log named no test. Two guards close that gap.

A test that runs longer than ``test_time_limit`` seconds is failed with its
own name: a watchdog thread prints every thread's stack and then signals the
main thread, whose handler fails the test, so pytest reports it like any
failure and the run goes on. A test stuck where no signal reaches it is ended
by ``faulthandler`` a minute later, which prints the stacks and stops the
process, so the controller names it as the test its worker crashed in.

The run prints its ``SLOWEST`` tests at the end. In a CI group (named by
``DEVORG_TEST_GROUP``) the run also stops itself once ``group_time_limit``
seconds have passed, before the job's own limit can cancel it, so the slowest
tests and the stop reason still reach the log.

It is a pytest plugin, loaded after ``conftest`` imported it, so pytest must
not rewrite it: PYTEST_DONT_REWRITE.
"""

from __future__ import annotations

import faulthandler
import os
import signal
import sys
import threading
import time
from collections import defaultdict
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator
    from types import FrameType

#: How many of the slowest tests the run names.
SLOWEST = 10

#: The setting that limits one test, in seconds; 0 switches the guard off.
TEST_LIMIT_INI = "test_time_limit"

#: The setting that limits a CI group's whole run, in seconds; 0 switches it off.
GROUP_LIMIT_INI = "group_time_limit"

#: The variable CI sets to name the group a job runs.
GROUP_ENV = "DEVORG_TEST_GROUP"

#: The signal the watchdog sends the main thread; the suite uses SIGALRM itself.
_HANG_SIGNAL = signal.SIGUSR1

#: How long after the limit ``faulthandler`` ends a test no signal could reach.
_BACKSTOP_SECONDS = 60


class _Run:
    """What the guards keep for one run: each test's time, the clock and the config."""

    def __init__(self) -> None:
        self.durations: defaultdict[str, float] = defaultdict(float)
        self.started = time.monotonic()
        self.limit = 0.0
        self.config: pytest.Config | None = None


_run = _Run()


def pytest_addoption(parser: pytest.Parser) -> None:
    """Add the two time limits as settings."""
    parser.addini(TEST_LIMIT_INI, "seconds one test may run before it fails (0: no limit)", default="0")
    parser.addini(
        GROUP_LIMIT_INI, "seconds a CI group's run may take before it stops (0: no limit)", default="0"
    )


def pytest_configure(config: pytest.Config) -> None:
    """Keep the config for the group limit, and start the group's clock."""
    _run.config = config
    _run.started = time.monotonic()


def _fail_hanging_test(_signum: int, _frame: FrameType | None) -> None:
    """Fail the test the main thread is running; its traceback shows where it waited."""
    pytest.fail(f"the test ran longer than its limit of {_run.limit:g} s")


def _report_hang(nodeid: str) -> None:
    """Print the hanging test's name and every thread's stack, then fail it."""
    sys.stderr.write(
        f"\nHANGING TEST: {nodeid} ran longer than {_run.limit:g} s; the stack of every thread:\n"
    )
    sys.stderr.flush()
    faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
    os.kill(os.getpid(), _HANG_SIGNAL)


def _guard_applies(limit: float) -> bool:
    """A signal handler can be set only from the main thread."""
    return limit > 0 and threading.current_thread() is threading.main_thread()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item: pytest.Item) -> Iterator[None]:
    """Run one test under the watchdog, when a limit is set."""
    limit = float(item.config.getini(TEST_LIMIT_INI))
    if not _guard_applies(limit):
        yield
        return
    _run.limit = limit
    previous = signal.signal(_HANG_SIGNAL, _fail_hanging_test)
    watchdog = threading.Timer(limit, _report_hang, args=(item.nodeid,))
    watchdog.daemon = True
    watchdog.start()
    faulthandler.dump_traceback_later(limit + _BACKSTOP_SECONDS, exit=True)
    try:
        yield
    finally:
        watchdog.cancel()
        faulthandler.cancel_dump_traceback_later()
        signal.signal(_HANG_SIGNAL, previous)


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    """Add each phase's time to its test, and stop a CI group that ran out of time."""
    _run.durations[report.nodeid] += report.duration
    _stop_when_group_is_late(_run.config)


def _group_limit(config: pytest.Config | None) -> float:
    """The group's limit in seconds; 0 outside a CI group and in a worker, which the controller stops."""
    if config is None or not os.environ.get(GROUP_ENV) or hasattr(config, "workerinput"):
        return 0.0
    return float(config.getini(GROUP_LIMIT_INI))


def _stop_when_group_is_late(config: pytest.Config | None) -> None:
    """End the run when a CI group passes its limit, so its summary still prints."""
    limit = _group_limit(config)
    if limit > 0 and time.monotonic() - _run.started > limit:
        pytest.exit(
            f"the group ran longer than its limit of {limit:g} s; the slowest tests are named above",
            returncode=1,
        )


def slowest(durations: dict[str, float], count: int = SLOWEST) -> list[tuple[str, float]]:
    """The ``count`` slowest tests, slowest first."""
    return sorted(durations.items(), key=lambda pair: pair[1], reverse=True)[:count]


@pytest.hookimpl(trylast=True)
def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    """Name the slowest tests, also when the run was stopped early."""
    if not _run.durations:
        return
    terminalreporter.write_sep("=", f"the {SLOWEST} slowest tests")
    for nodeid, seconds in slowest(_run.durations):
        terminalreporter.write_line(f"{seconds:8.2f}s {nodeid}")
