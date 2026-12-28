"""Fail the test that leaves a child process running (issue #4986).

A test that starts ``git``, a shell script or a stand-in engine and leaves it
running can still write to the operator's folders after the test has ended,
and the folder snapshot then blames whichever test runs at that moment
(DEL-R38, DEL-R66). This guard notes the processes alive before each test;
afterwards it looks at every new one this worker started, as a descendant or
by the suite's mark when the child was orphaned, and fails the test with each
command line. It ends only those processes, by their process ids (DEL-R10).

Two kinds are handled apart (issue #5378). A tmux process is reported but
never signalled, since the suite refuses any SIGKILL aimed at tmux. Podman's
rootless pause process, ``catatonit -P``, is kept by podman on purpose, so
it is no test's leftover and is not reported at all.
"""

from __future__ import annotations

import contextlib
import os
import signal
import time
from pathlib import Path
from typing import TYPE_CHECKING

import _process_guard
import pytest

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Collection, Iterator

_PROC = Path("/proc")

#: How long a child the test let go may take to exit, on a loaded machine.
GRACE_S = 2.0


def process_ids() -> set[int]:
    """Every process id alive on the machine now; empty where there is no ``/proc``."""
    if not _PROC.is_dir():
        return set()
    return {int(entry.name) for entry in _PROC.iterdir() if entry.name.isdigit()}


def _stat(pid: int) -> list[str] | None:
    """The fields of ``/proc/<pid>/stat`` after the command name, or None once it is gone."""
    try:
        text = (_PROC / str(pid) / "stat").read_text()
    except OSError:
        return None
    return text.rsplit(")", 1)[1].split()


def _alive(pid: int) -> bool:
    """Whether ``pid`` still runs; a zombie has exited and only waits to be reaped."""
    fields = _stat(pid)
    return fields is not None and fields[0] not in ("Z", "X")


def _descends_from_worker(pid: int) -> bool:
    me = os.getpid()
    for _ in range(4096):
        fields = _stat(pid)
        if fields is None or pid <= 1:
            return False
        pid = int(fields[1])
        if pid == me:
            return True
    return False


def _carries_worker_mark(pid: int) -> bool:
    """Whether ``pid`` inherited this worker's own mark, even after its parent ended."""
    mark = os.environ.get(_process_guard.MARK)
    if not mark:
        return False
    try:
        environ = (_PROC / str(pid) / "environ").read_bytes()
    except OSError:
        return False
    return f"{_process_guard.MARK}={mark}".encode() in environ.split(b"\0")


def started_by_worker(pid: int) -> bool:
    """Whether this worker started ``pid``: its descendant, or a detached child with its mark."""
    return pid != os.getpid() and (_descends_from_worker(pid) or _carries_worker_mark(pid))


def command_line(pid: int) -> str:
    """The command line of ``pid``, as one string, or a note once it has gone."""
    try:
        raw = (_PROC / str(pid) / "cmdline").read_bytes()
    except OSError:
        return "<gone>"
    return " ".join(part.decode(errors="replace") for part in raw.split(b"\0") if part) or "<no command line>"


def _program(command: str) -> str:
    """The last part of the program's path in ``command``."""
    return command.split(" ", 1)[0].rsplit("/", 1)[-1]


def is_tmux(command: str) -> bool:
    """Whether ``command`` runs tmux, which the guard reports but never signals."""
    return _program(command).startswith("tmux")


def is_podman_pause(command: str) -> bool:
    """Whether ``command`` is podman's pause process, which podman keeps on purpose."""
    return _program(command) == "catatonit" and "-P" in command.split()


def left_running(before: Collection[int]) -> dict[int, str]:
    """The processes this worker started since ``before`` that still run after ``GRACE_S``.

    Each maps to its command line, read before anything is ended.
    """
    found = [pid for pid in process_ids() - set(before) if _alive(pid) and started_by_worker(pid)]
    deadline = time.monotonic() + GRACE_S
    while found and time.monotonic() < deadline:
        time.sleep(0.05)
        found = [pid for pid in found if _alive(pid)]
    commands = {pid: command_line(pid) for pid in sorted(found)}
    return {pid: command for pid, command in commands.items() if not is_podman_pause(command)}


def end(found: dict[int, str]) -> None:
    """End exactly the processes in ``found``, by their ids; one that is gone is skipped.

    A tmux process is never signalled. The signal still passes the suite's
    signal guard, which refuses a process the worker did not start (issue #4967).
    """
    for pid, command in found.items():
        if is_tmux(command) or not started_by_worker(pid):
            continue
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            continue


def _listed(pid: int, command: str) -> str:
    fate = "left running, never signalled" if is_tmux(command) else "ended"
    return f"pid {pid} ({fate}): {command}"


def end_process_group(child: subprocess.Popen[bytes]) -> None:
    """End ``child`` and every process in its group; it must run in a session of its own.

    A shell whose child was orphaned leaves that child in the shell's group,
    so ending the group ends it too (issue #5378).
    """
    with contextlib.suppress(ProcessLookupError):
        os.killpg(child.pid, signal.SIGKILL)
    child.wait()


def complaint(test: str, found: dict[int, str]) -> str:
    """The failure that names the test and each process it left running."""
    listed = "; ".join(_listed(pid, command) for pid, command in found.items())
    return (
        f"{test} left {len(found)} child process(es) running: {listed}. "
        "Wait for every process the test starts before it returns (issue #4986, DEL-R38)"
    )


@pytest.fixture(autouse=True)
def no_child_process_outlives_its_test(request: pytest.FixtureRequest) -> Iterator[None]:
    """Fail a test whose child processes still run once it is over, and end them."""
    before = process_ids()
    yield
    found = left_running(before)
    if found:
        end(found)
        pytest.fail(complaint(request.node.nodeid, found))
