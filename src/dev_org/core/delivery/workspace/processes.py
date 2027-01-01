"""Folder-scoped process discovery the delivery and the doctor both read (t-GH-879).

The delivery ends, before its own check, anything an engine session left
running in its own folder, and the doctor lists the same leaks in folders
whose delivery has ended. Both need to see which processes are running in a
delivery folder and whether each was started by this program's engine. An
engine-started process is marked in its environment with the owner id (the
adapter contract's :data:`dev_org.model.contracts.adapter_contracts.engine.OWNER_ENV`): its owner is
the process that started it. A marked process whose owner is gone is a
leftover a past session left running, which the delivery may end and the
doctor lists; a process without the mark was started by a person and is
never dev-org's to stop.

This is core policy over dev-org's own processes, not an adapter that talks
to an outside system, so it lives in core and is shared by the delivery (a
core lifecycle) and the doctor (a command view). Core depends on the adapter
contract, never on a concrete engine (ADR-DEV-012).
"""

from __future__ import annotations

import os
import pathlib
import signal
from dataclasses import dataclass

from dev_org.model.contracts.adapter_contracts.engine import ATTEMPT_ENV, OWNER_ENV, attempt_mark

#: Where the kernel shows every process. A test points this at a made-up tree.
_PROBE_ROOT = pathlib.Path("/proc")

#: The mark that says "this process is a local check of attempt N of issue M"
#: (issue #3004). It is not the engine's own mark, because a ``dev-org`` command
#: that carries that one refuses to decide for the operator, and the checks'
#: tests run such commands.
CHECK_ENV = "DEVORG_CHECK_ATTEMPT"


@dataclass(frozen=True)
class ProcessInfo:
    """One process found running in a delivery folder.

    ``pid`` is its process id, ``command`` its command line ("" when the
    kernel no longer shows it), and ``owner`` is the starter the owner mark
    names: the live starter's id, "" when the mark is present but the
    starter is gone (a leftover), or ``None`` when the process carries no
    mark (a person's, not dev-org's to stop).
    """

    pid: int
    command: str
    owner: str | None


def _marked(pid: int, name: str) -> str | None:
    """The value of one mark in a process's environment; None without it or when unreadable."""
    try:
        environment = (_PROBE_ROOT / str(pid) / "environ").read_bytes()
    except OSError:
        return None
    entries = (entry.partition(b"=") for entry in environment.split(b"\0"))
    return next(
        (value.decode(errors="replace").strip() for key, _, value in entries if key == name.encode()), None
    )


def process_owner(pid: int) -> str | None:
    """The starter an engine-started process names; "" when that is gone.

    The answer comes from the owner mark the adapter puts in the environment
    of every engine process it starts (t-GH-879). No mark, or an environment
    that cannot be read, means somebody else started the process and it is
    never ours to stop (``None``); a mark whose starter is no longer alive
    means a past session left it behind ("").
    """
    starter = _marked(pid, OWNER_ENV)
    if starter is None:
        return None
    alive = starter.isdigit() and (_PROBE_ROOT / starter).exists()
    return starter if alive else ""


def _command_of(pid: int) -> str:
    """One process's command line, joined with spaces; empty when unreadable."""
    try:
        raw = (_PROBE_ROOT / str(pid) / "cmdline").read_bytes().rstrip(b"\0")
    except OSError:
        return ""
    return " ".join(part.decode(errors="replace") for part in raw.split(b"\0") if part)


def processes_with_cwd(folder: pathlib.Path) -> list[ProcessInfo]:
    """Every process whose working directory is ``folder``, with its owner.

    ``[]`` when the process table cannot be read at all (a test without it),
    or when ``folder`` itself is missing; individual unreadable entries are
    skipped so one gap never hides the rest.
    """
    try:
        target = str(folder.resolve())
    except OSError:
        return []
    found: list[ProcessInfo] = []
    try:
        entries = _PROBE_ROOT.iterdir()
    except OSError:
        return []
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            cwd = entry.joinpath("cwd").resolve()
        except OSError:
            continue
        if str(cwd) != target:
            continue
        pid = int(entry.name)
        found.append(
            ProcessInfo(
                pid=pid,
                command=_command_of(pid),
                owner=process_owner(pid),
            )
        )
    return found


def _parent_of(pid: int) -> int:
    """The parent's process id, or 0 when the kernel no longer shows it."""
    try:
        stat = (_PROBE_ROOT / str(pid) / "stat").read_text()
    except OSError:
        return 0
    # The command sits in parentheses and may hold spaces; the parent follows it.
    fields = stat.rpartition(")")[2].split()
    return int(fields[1]) if len(fields) > 1 and fields[1].isdigit() else 0


def _ancestors(pid: int) -> set[int]:
    """Every process above ``pid``, up to the first process."""
    found: set[int] = set()
    parent = _parent_of(pid)
    while parent > 1 and parent not in found:
        found.add(parent)
        parent = _parent_of(parent)
    return found


def spared(pid: int) -> bool:
    """Whether ``pid`` must never be ended, owner mark or not (issue #1987).

    A tmux server holds every window dev-org runs in, and the processes
    above this one are what it runs under. On 15 December the ``devorg``
    tmux server was started from an engine session inside a delivery
    folder, so it carries the owner mark and that folder as its working
    directory: a leftover by every other sign. The shell tmux runs in
    each window is spared too, since ending it closes the window.
    """
    return _is_tmux(pid) or _is_tmux(_parent_of(pid)) or pid in _ancestors(os.getpid())


def _is_tmux(pid: int) -> bool:
    """Whether ``pid`` runs tmux; a shell tmux runs in a window is spared with it."""
    program = _command_of(pid).split(" ", 1)[0] if pid > 0 else ""
    return pathlib.PurePath(program).name.startswith("tmux")


def check_mark(attempt_id: str) -> dict[str, str]:
    """The mark for the environment of an attempt's local checks, or nothing without an attempt."""
    mark = attempt_mark(attempt_id).get(ATTEMPT_ENV)
    return {} if mark is None else {CHECK_ENV: mark}


def _belongs_to(pid: int, mark: str) -> bool:
    """Whether ``pid`` is an engine or a local check of the attempt ``mark`` names."""
    return mark in (_marked(pid, ATTEMPT_ENV), _marked(pid, CHECK_ENV))


def _in_marked_tmux(pid: int, mark: str) -> bool:
    """Whether ``pid`` got its attempt mark from a tmux server an engine once started.

    Everything in such a server's windows carries the mark, the operator's
    own programs too, so none of it is the attempt's to end (issue #1987).
    """
    while pid > 1 and _belongs_to(pid, mark):
        if _is_tmux(pid):
            return True
        pid = _parent_of(pid)
    return False


def attempt_processes(attempt_id: str) -> list[int]:
    """The engine and local check processes of one attempt, found by their mark (issues #2760, #3004).

    A process :func:`spared` names, or one in a tmux window, is left out.
    ``[]`` when the process table cannot be read.
    """
    mark = attempt_mark(attempt_id).get(ATTEMPT_ENV)
    if mark is None:
        return []
    try:
        pids = [int(entry.name) for entry in _PROBE_ROOT.iterdir() if entry.name.isdigit()]
    except OSError:
        return []
    ours = [pid for pid in pids if _belongs_to(pid, mark)]
    return [pid for pid in ours if not (spared(pid) or _in_marked_tmux(pid, mark))]


def leftovers(folder: pathlib.Path) -> list[ProcessInfo]:
    """The marked processes in ``folder`` a delivery may end: never a spared one."""
    return [info for info in processes_with_cwd(folder) if info.owner is not None and not spared(info.pid)]


def kill(pid: int) -> None:
    """Stop one process with SIGKILL; best-effort, a missing process is fine.

    A process :func:`spared` names is left running.
    """
    if spared(pid):
        return
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError, ValueError:
        return


__all__ = [
    "CHECK_ENV",
    "ProcessInfo",
    "attempt_processes",
    "check_mark",
    "kill",
    "leftovers",
    "process_owner",
    "processes_with_cwd",
    "spared",
]
