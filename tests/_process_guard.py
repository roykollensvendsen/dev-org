"""Let a test signal only the processes it started itself (issue #4967).

A test that calls ``os.kill`` or ``os.killpg`` on a pid it read from a state
folder could stop the operator's running loop. ``refuse_foreign_signals`` is an
audit hook: while a test runs, a signal to a process that is neither the test
process nor one of its descendants raises before the signal is sent. A probe
with signal 0 sends nothing and always passes.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_PROC = Path("/proc")

#: The environment variable that lists the test processes a process descends from.
MARK = "DEVORG_TEST_SIGNAL_OWNERS"


def _stat_field(pid: int, index: int) -> int | None:
    """One number from ``/proc/<pid>/stat`` after the command name, or None when gone."""
    try:
        stat = (_PROC / str(pid) / "stat").read_text()
    except OSError:
        return None
    return int(stat.rsplit(")", 1)[1].split()[index])


def parent_of(pid: int) -> int | None:
    """The parent pid of ``pid``, or None when it is gone."""
    return _stat_field(pid, 1)


def _descends_from_us(pid: int) -> bool:
    own = os.getpid()
    current: int | None = pid
    while current is not None and current > 1:
        if current == own:
            return True
        current = parent_of(current)
    return False


def carries_our_mark(pid: int) -> bool:
    """Whether ``pid`` inherited this process's mark, even after its parent ended.

    A grandchild whose parent exits is adopted by init and loses its ancestry,
    but it keeps the environment it was started with.
    """
    try:
        environ = (_PROC / str(pid) / "environ").read_bytes()
    except OSError:
        return False
    prefix = f"{MARK}=".encode()
    for entry in environ.split(b"\0"):
        if entry.startswith(prefix):
            return str(os.getpid()) in entry[len(prefix) :].decode().split(":")
    return False


def is_ours(pid: int) -> bool:
    """Whether ``pid`` is this process, a descendant of it, or already gone."""
    if _descends_from_us(pid) or carries_our_mark(pid):
        return True
    return not (_PROC / str(pid)).exists()


def group_members(pgid: int) -> list[int]:
    """The pids whose process group is ``pgid``."""
    pids = (int(entry.name) for entry in _PROC.iterdir() if entry.name.isdigit())
    return [pid for pid in pids if _stat_field(pid, 2) == pgid]


def group_is_ours(pgid: int) -> bool:
    """Whether the test made the group: its leader is ours, or every live member is."""
    if pgid <= 0:
        return False
    if (_PROC / str(pgid)).exists() and is_ours(pgid):
        return True
    return all(is_ours(member) for member in group_members(pgid))


def _allowed(event: str, target: int) -> bool:
    if event == "os.killpg":
        return group_is_ours(target)
    if target <= 0:
        return group_is_ours(-target) if target < 0 else False
    return is_ours(target)


def refuse_foreign_signals(event: str, args: tuple[object, ...]) -> None:
    """Audit hook: refuse a signal from a test to a process it did not start."""
    if event not in {"os.kill", "os.killpg"} or not _PROC.is_dir():
        return
    test = os.environ.get("PYTEST_CURRENT_TEST")
    if test is None or len(args) < 2:
        return
    target, signal = args[0], args[1]
    if not isinstance(target, int) or signal == 0 or _allowed(event, target):
        return
    message = (
        f"{test} sent signal {signal} to pid {target} through {event}, "
        "a process the test did not start; the signal was not sent"
    )
    raise PermissionError(message)


def install() -> None:
    """Mark this process's children and add the hook; an audit hook cannot be removed."""
    owners = [owner for owner in os.environ.get(MARK, "").split(":") if owner]
    os.environ[MARK] = ":".join([*owners, str(os.getpid())])
    sys.addaudithook(refuse_foreign_signals)
