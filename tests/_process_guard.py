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

from dev_org.core.adapter_contracts.engine import ATTEMPT_ENV, OWNER_ENV
from dev_org.core.processes import CHECK_ENV

#: The attempt marks a test handed to a process it started, as ``KEY=value``.
#: A check run in a container box is a child of the container runtime, not of
#: the test, but it still carries the mark the test gave it.
_GIVEN: set[bytes] = set()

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
    """Mark every process the suite starts, so a detached one is still known as its own.

    Each process takes a fresh mark rather than the one it inherited: a test
    worker shares its parent's mark with the parent and every sibling worker,
    none of which the test started.
    """
    os.environ[MARK] = f"{os.getpid()}-{secrets.token_hex(8)}"


def _own_marks() -> set[bytes]:
    """The environment entries that prove this process started the one carrying them.

    The suite's mark is lost when a caller builds a child's environment from
    scratch, as the engine adapter does; that child still carries dev-org's
    owner mark with this process's pid, and keeps it after it is orphaned.
    """
    marks = {f"{OWNER_ENV}={os.getpid()}".encode(), *_GIVEN}
    mark = os.environ.get(MARK)
    if mark:
        marks.add(f"{MARK}={mark}".encode())
    return marks


def _carries_mark(pid: int) -> bool:
    try:
        environ = (_PROC / str(pid) / "environ").read_bytes()
    except ProcessLookupError:
        # The process is exiting and its memory is gone; a signal harms nothing.
        return True
    except OSError:
        return False
    if not environ:
        # An older kernel reads an exiting process's environment as empty instead.
        return _memory_gone(pid)
    return not _own_marks().isdisjoint(environ.split(b"\0"))


def _memory_gone(pid: int) -> bool:
    """Whether ``pid`` has no memory left, so it is exiting and a signal harms nothing.

    A boxed check's other processes die with the box's first one, so a test
    that ends them one by one reaches the rest while they exit.
    """
    try:
        status = (_PROC / str(pid) / "status").read_text()
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return "\nVmSize:" not in status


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


def _given_pairs(args: object, env: object) -> list[str]:
    """The ``KEY=value`` entries a process is started with, in its environment or its arguments.

    A container box passes the mark as ``--env KEY=value`` arguments, not in
    the environment of the runtime it starts.
    """
    pairs = [f"{key}={value}" for key, value in env.items()] if isinstance(env, dict) else []
    if isinstance(args, (list, tuple)):
        pairs += [str(arg) for arg in args]
    return [pair.decode() if isinstance(pair, bytes) else pair for pair in pairs]


def _note_given_marks(args: object, env: object) -> None:
    """Remember the attempt marks a process this test starts is given."""
    for pair in _given_pairs(args, env):
        key, _, value = pair.partition("=")
        # A mark the suite itself inherited is shared with the operator's processes.
        if key in (ATTEMPT_ENV, CHECK_ENV) and value and value != os.environ.get(key):
            _GIVEN.add(pair.encode())


def refuse_foreign_signal(event: str, hook_args: tuple[object, ...]) -> None:
    """Audit hook: raise before a signal reaches a process outside the test."""
    if event == "subprocess.Popen":
        _note_given_marks(hook_args[1], hook_args[3])
        return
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
