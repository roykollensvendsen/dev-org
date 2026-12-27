"""Let a test signal only the processes it started itself (issue #4967).

A test that calls ``os.kill`` or ``os.killpg`` on a pid it read from a state
folder could stop one of the operator's real processes, such as the running
loop (DEL-R38). ``refuse_foreign_signal`` is an audit hook that refuses a
signal to any process that is not this process, one of its descendants, or a
detached process carrying the suite's mark, and to a process group with such
a stranger in it. The signal is never sent.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path

_PROC = Path("/proc")

#: The variable that marks a process this suite started, inherited by its children.
MARK = "DEVORG_TEST_PROCESS_MARK"

#: The refusals of the running test, so a test that swallowed the error still fails.
_REFUSED: list[str] = []


class ForeignSignalError(PermissionError):
    """Raised instead of sending a signal to a process the test did not start."""


def _stat_fields(pid: int) -> list[str] | None:
    try:
        text = (_PROC / str(pid) / "stat").read_text()
    except OSError:
        return None
    return text.rsplit(")", 1)[1].split()


def mark_children() -> None:
    """Mark every process the suite starts, so a detached one is still known as its own."""
    os.environ.setdefault(MARK, f"{os.getpid()}-{secrets.token_hex(8)}")


def _carries_mark(pid: int) -> bool:
    mark = os.environ.get(MARK)
    if not mark:
        return False
    try:
        environ = (_PROC / str(pid) / "environ").read_bytes()
    except OSError:
        return False
    return f"{MARK}={mark}".encode() in environ.split(b"\0")


def _is_own(pid: int) -> bool:
    """Whether the test started ``pid``; a gone pid harms nobody."""
    return _carries_mark(pid) or _descends(pid)


def _descends(pid: int) -> bool:
    """Whether ``pid`` is this process or a descendant; a gone pid harms nobody."""
    me = os.getpid()
    seen = 0
    while pid > 1 and seen < 4096:
        if pid == me:
            return True
        fields = _stat_fields(pid)
        if fields is None:
            return seen == 0
        pid = int(fields[1])
        seen += 1
    return False


def _group_is_own(pgid: int) -> bool:
    if not _PROC.is_dir():
        return True
    for entry in _PROC.iterdir():
        fields = _stat_fields(int(entry.name)) if entry.name.isdigit() else None
        if fields is not None and int(fields[2]) == pgid and not _is_own(int(entry.name)):
            return False
    return True


def foreign_target(event: str, pid: int, sig: int) -> bool:
    """Whether a kill event aims at a process or group the test does not own."""
    if sig == 0 or not _PROC.is_dir():
        return False
    if event == "os.killpg":
        return not _group_is_own(pid)
    if pid == 0:
        return not _group_is_own(os.getpgrp())
    if pid < 0:
        return not _group_is_own(-pid)
    return not _is_own(pid)


def refuse_foreign_signal(event: str, hook_args: tuple[object, ...]) -> None:
    """Audit hook: raise before a signal reaches a process outside the test."""
    if event not in ("os.kill", "os.killpg"):
        return
    pid, sig = int(hook_args[0]), int(hook_args[1])  # type: ignore[call-overload]
    if not foreign_target(event, pid, sig):
        return
    test = os.environ.get("PYTEST_CURRENT_TEST", "<no test>").rsplit(" ", 1)[0]
    message = (
        f"{test} called {event}({pid}, {sig}) on a process it did not start; "
        "the signal was not sent (issue #4967, DEL-R38)"
    )
    _REFUSED.append(message)
    raise ForeignSignalError(message)


def take_refusals() -> list[str]:
    """Return and forget the refusals since the last call."""
    refused = list(_REFUSED)
    _REFUSED.clear()
    return refused
