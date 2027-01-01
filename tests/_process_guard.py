"""Let a test signal only the processes it started itself (issue #4967).

A test that calls ``os.kill`` or ``os.killpg`` on a pid it read from a state
folder could stop one of the operator's real processes, such as the running
loop (DEL-R38). ``refuse_foreign_signal`` is an audit hook that refuses a
signal to any process that is not this process, one of its descendants, or a
detached process carrying the suite's mark, or a process under the monitor of
a container the test started itself, and to a process group with such a
stranger in it. The signal is never sent.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path

from dev_org.core.delivery.workspace.processes import CHECK_ENV
from dev_org.model.contracts.adapter_contracts.engine import ATTEMPT_ENV, OWNER_ENV

#: The attempt marks a test handed to a process it started, as ``KEY=value``.
#: A check run in a container box is a child of the container runtime, not of
#: the test, but it still carries the mark the test gave it.
_GIVEN: set[bytes] = set()

#: The names of the containers this test started with ``podman run --name``.
#: A rootless container's processes live in another user namespace, so their
#: environment may be unreadable, and they descend from the container monitor
#: (``conmon``), not from the test (issue #5368).
_CONTAINERS: set[str] = set()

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


def _environ(pid: int) -> list[bytes] | OSError:
    """The ``KEY=value`` entries of a process's environment, or the error that hid them."""
    try:
        return (_PROC / str(pid) / "environ").read_bytes().split(b"\0")
    except OSError as error:
        return error


def _carries_mark(pid: int) -> bool:
    environ = _environ(pid)
    if isinstance(environ, ProcessLookupError):
        # The process is exiting and its memory is gone; a signal harms nothing.
        return True
    if isinstance(environ, OSError):
        return False
    return not _own_marks().isdisjoint(environ)


def _is_own(pid: int) -> bool:
    """Whether the test started ``pid``; a gone pid harms nobody."""
    return _carries_mark(pid) or _descends(pid) or _in_own_container(pid) or _gone(pid)


def _gone(pid: int) -> bool:
    """Whether ``pid`` exited while the guard looked at it (issue #5368).

    Ending a box ends all its processes at once, so a later pid of the box can
    vanish between the guard's reads; the signal it was refused reaches nobody.
    """
    return not (_PROC / str(pid)).exists()


def _cmdline(pid: int) -> list[str]:
    try:
        raw = (_PROC / str(pid) / "cmdline").read_bytes()
    except OSError:
        return []
    return raw.decode(errors="replace").split("\0")


def _value_after(args: list[str], flags: tuple[str, ...]) -> str | None:
    """The argument that follows the first of ``flags`` in ``args``, if any."""
    for index, arg in enumerate(args[:-1]):
        if arg in flags:
            return args[index + 1]
    return None


def monitored_container(pid: int) -> str | None:
    """The container name a ``conmon`` process watches, or None for any other process."""
    args = _cmdline(pid)
    if not args or Path(args[0]).name != "conmon":
        return None
    return _value_after(args, ("-n", "--name"))


def _in_own_container(pid: int) -> bool:
    """Whether ``pid`` runs under the monitor of a container this test started."""
    seen = 0
    while pid > 1 and seen < 64:
        if monitored_container(pid) in _CONTAINERS:
            return True
        fields = _stat_fields(pid)
        if fields is None:
            return False
        pid = int(fields[1])
        seen += 1
    return False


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


def _group_strangers(pgid: int) -> list[int]:
    """The processes in group ``pgid`` the test did not start."""
    if not _PROC.is_dir():
        return []
    pids = [int(entry.name) for entry in _PROC.iterdir() if entry.name.isdigit()]
    return [pid for pid in pids if _in_group(pid, pgid) and not _is_own(pid)]


def _in_group(pid: int, pgid: int) -> bool:
    fields = _stat_fields(pid)
    return fields is not None and int(fields[2]) == pgid


def _group_is_own(pgid: int) -> bool:
    return not _group_strangers(pgid)


def _first_stranger(event: str, pid: int) -> int | None:
    """The process a refused signal would have reached that made the guard refuse it."""
    if event == "os.kill" and pid > 0:
        return pid
    group = os.getpgrp() if pid == 0 else abs(pid)
    strangers = _group_strangers(group)
    return strangers[0] if strangers else None


def _environ_seen(pid: int) -> str:
    """What the guard read of a process's environment, for the refusal message."""
    environ = _environ(pid)
    if isinstance(environ, OSError):
        return f"its environment could not be read ({type(environ).__name__}: {environ})"
    keys = {MARK, OWNER_ENV, ATTEMPT_ENV, CHECK_ENV}
    carried = sorted(e.decode(errors="replace") for e in environ if e.partition(b"=")[0].decode() in keys)
    return f"its environment was read and carries {carried or 'no mark'}"


def describe(pid: int) -> str:
    """What the guard saw of ``pid``: name, parent, environment, and the marks it missed (issue #5365)."""
    fields = _stat_fields(pid)
    try:
        name = (_PROC / str(pid) / "comm").read_text().strip()
    except OSError as error:
        name = f"<unknown: {type(error).__name__}>"
    parent = fields[1] if fields is not None else "<unknown>"
    missing = sorted(mark.decode(errors="replace") for mark in _own_marks())
    return (
        f"The guard saw pid {pid} named {name!r} with parent pid {parent}, not a descendant of "
        f"pid {os.getpid()}; {_environ_seen(pid)}; it looked for and did not find {missing}."
    )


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


def _note_started_container(args: object) -> None:
    """Remember the name of a container this test starts with ``podman run --name``."""
    if not isinstance(args, (list, tuple)) or "run" not in args:
        return
    name = _value_after([str(arg) for arg in args], ("--name",))
    if name:
        _CONTAINERS.add(name)


def refuse_foreign_signal(event: str, hook_args: tuple[object, ...]) -> None:
    """Audit hook: raise before a signal reaches a process outside the test."""
    if event == "subprocess.Popen":
        _note_given_marks(hook_args[1], hook_args[3])
        _note_started_container(hook_args[1])
        return
    if event not in ("os.kill", "os.killpg"):
        return
    pid, sig = int(hook_args[0]), int(hook_args[1])  # type: ignore[call-overload]
    if not foreign_target(event, pid, sig):
        return
    test = os.environ.get("PYTEST_CURRENT_TEST", "<no test>").rsplit(" ", 1)[0]
    stranger = _first_stranger(event, pid)
    message = (
        f"{test} called {event}({pid}, {sig}) on a process it did not start; "
        "the signal was not sent (issue #4967, DEL-R38). "
        + (describe(stranger) if stranger is not None else "")
    )
    _REFUSED.append(message)
    raise ForeignSignalError(message)


def take_refusals() -> list[str]:
    """Return and forget the refusals since the last call."""
    refused = list(_REFUSED)
    _REFUSED.clear()
    return refused
