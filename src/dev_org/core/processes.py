"""Folder-scoped process discovery the delivery and the doctor both read (t-GH-879).

The delivery ends, before its own check, anything an engine session left
running in its own folder, and the doctor lists the same leaks in folders
whose delivery has ended. Both need to see which processes are running in a
delivery folder and whether each was started by this program's engine. An
engine-started process is marked in its environment with the owner id (the
adapter contract's :data:`dev_org.agents.protocol.OWNER_ENV`): its owner is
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

from dev_org.agents.protocol import OWNER_ENV

#: Where the kernel shows every process. A test points this at a made-up tree.
_PROBE_ROOT = pathlib.Path("/proc")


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


def process_owner(pid: int) -> str | None:
    """The starter an engine-started process names; "" when that is gone.

    The answer comes from the owner mark the adapter puts in the environment
    of every engine process it starts (t-GH-879). No mark, or an environment
    that cannot be read, means somebody else started the process and it is
    never ours to stop (``None``); a mark whose starter is no longer alive
    means a past session left it behind ("").
    """
    try:
        environment = (_PROBE_ROOT / str(pid) / "environ").read_bytes()
    except OSError:
        return None
    for entry in environment.split(b"\0"):
        name, _, value = entry.partition(b"=")
        if name == OWNER_ENV.encode():
            starter = value.decode(errors="replace").strip()
            alive = starter.isdigit() and (_PROBE_ROOT / starter).exists()
            return starter if alive else ""
    return None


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


def kill(pid: int) -> None:
    """Stop one process with SIGKILL; best-effort, a missing process is fine."""
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError, ValueError:
        return


__all__ = ["ProcessInfo", "kill", "process_owner", "processes_with_cwd"]
