"""The suite's guard on the operator's live trace file (LOG-R9, DEL-R38, issue #6176).

The live loop appends every event it records to ``follow.jsonl`` in dev-org's
config folder. Tests once wrote made-up ``loop.picked`` events there: one
evening 124 of its first 399 lines came from test runs. This guard takes the
file's bytes and size when the session starts and fails the session when
they differ at its end, naming the file.

Around each test it compares the file's size and last change, so the failure
also names the tests, and the parallel worker, that ran while the file
changed. A worker hands its list to the controller, which judges the whole
run once every worker has ended.

The trace is not watched when the suite's own working copy lies inside one of
dev-org's real folders: pytest then runs straight in a shell beside the live
loop, which appends to the trace all the time. ``dev-org check`` and CI give
the suite a home of its own.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

import _live_folders_guard
import pytest

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Iterator

#: The name of the live loop's trace in dev-org's config folder.
TRACE_NAME = "follow.jsonl"

#: The key a parallel worker hands its suspects to the controller under.
SUSPECTS_KEY = "live_trace_suspects"

#: What the trace held: its bytes and size, or None when it did not exist.
Taken = tuple[bytes, int] | None

#: The trace's size and last change, or None when it did not exist.
Stamp = tuple[int, int] | None


def live_trace() -> Path | None:
    """The operator's trace file, or None when the suite runs inside dev-org's real folders."""
    folders = _live_folders_guard.watched(_live_folders_guard.live_folders(), os.path.realpath(Path.cwd()))
    if not folders:
        return None
    return Path(os.path.realpath(forms.config_dir())) / TRACE_NAME


#: The trace watched, fixed at import, before any test points the settings at
#: a folder of its own.
TRACE = live_trace()


def take(trace: Path | None) -> Taken:
    """The trace's bytes and size, or None when there is no trace to watch."""
    if trace is None:
        return None
    try:
        data = trace.read_bytes()
    except FileNotFoundError:
        return None
    return data, len(data)


def stamp(trace: Path | None) -> Stamp:
    """The trace's size and last change, cheap enough to take around every test."""
    if trace is None:
        return None
    try:
        stat = trace.stat()
    except FileNotFoundError:
        return None
    return stat.st_size, stat.st_mtime_ns


def complaint(trace: Path, before: Taken, after: Taken, suspects: list[str]) -> str:
    """The failure text: the file, its size before and after, and the tests that ran meanwhile."""
    sizes = f"{before[1] if before else 'absent'} -> {after[1] if after else 'absent'} bytes"
    text = f"the operator's live trace {trace} changed during the suite ({sizes}) (LOG-R9, DEL-R38)"
    if suspects:
        text += "; it changed while these ran: " + ", ".join(suspects)
    return text + "; give the test a config folder of its own through dev_org.foundation.state.forms"


#: The trace when the session started, and the tests that ran while it changed.
_AT_START: list[Taken] = [None]
SUSPECTS: list[str] = []


def _worker() -> str:
    """The parallel worker this process is, or ``main`` without one."""
    return os.environ.get("PYTEST_XDIST_WORKER", "main")


@pytest.hookimpl(tryfirst=True)
def pytest_sessionstart(session: pytest.Session) -> None:
    """Take the trace's bytes and size before any test or worker runs."""
    del session
    SUSPECTS.clear()
    _AT_START[0] = take(TRACE)


@pytest.fixture(autouse=True)
def the_live_trace_is_left_alone(request: pytest.FixtureRequest) -> Iterator[None]:
    """Note the test, and its worker, that ran while the operator's trace changed."""
    before = stamp(TRACE)
    yield
    if stamp(TRACE) != before:
        SUSPECTS.append(f"{request.node.nodeid} on worker {_worker()}")


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node: object) -> None:
    """Add the suspects a finished parallel worker noted to the controller's list."""
    SUSPECTS.extend(getattr(node, "workeroutput", {}).get(SUSPECTS_KEY, []))


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Fail the session when the trace's bytes differ from the start, naming the file.

    A worker hands its suspects on; the controller judges after every worker ended.
    """
    output = getattr(session.config, "workeroutput", None)
    if output is not None:
        output[SUSPECTS_KEY] = list(SUSPECTS)
        return
    after = take(TRACE)
    if TRACE is None or after == _AT_START[0]:
        return
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if reporter is not None:
        reporter.write_line(complaint(TRACE, _AT_START[0], after, SUSPECTS), red=True)
    if exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
