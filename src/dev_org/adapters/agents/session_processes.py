"""Stop what a diagnosis session started, so nothing outlives it (issue #5839).

On 29 December a diagnosis session's ``dev-org check`` never ended; its
pytest workers ran on for six hours after the session's folder was gone.
Two guards close that: the session runs in a process group of its own,
which is ended on timeout and when the session ends, and before a session
folder is removed every process working or running from inside it is
stopped.

A tmux server, the shell of a tmux window, and the processes above this one
are always spared (issue #330): ending them would close the operator's
windows or this loop itself.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import time
from pathlib import Path

#: Where the kernel shows each process.
PROC = Path("/proc")

#: How long a stopped process gets to end before it is killed.
GRACE_S = 2.0


def finish_in_group(child: subprocess.Popen[str], stdin: str, timeout_s: int) -> tuple[int, str] | None:
    """Feed ``child`` and wait at most ``timeout_s``; its exit code and output, ``None`` on timeout.

    ``child`` was started with ``start_new_session=True``, so it leads a
    process group of its own. The whole group is ended when the wait
    returns, timed out or not, so a check the session left running does not
    go on without it.
    """
    try:
        out, _err = child.communicate(stdin, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        stop_group(child.pid)
        child.communicate()
        return None
    stop_group(child.pid)
    return child.returncode, out


def stop_group(group: int) -> None:
    """End every process left in ``group``: a stop, then a kill after the grace."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(group, signal.SIGTERM)
        deadline = time.monotonic() + GRACE_S
        while time.monotonic() < deadline:
            os.killpg(group, 0)
            time.sleep(0.05)
        os.killpg(group, signal.SIGKILL)


def stop_processes_in(folder: Path) -> list[int]:
    """Stop each process whose working folder or program lies inside ``folder``; their ids."""
    found = [pid for pid in processes_in(folder) if not spared(pid)]
    for pid in found:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + GRACE_S
    while time.monotonic() < deadline and any(alive(pid) for pid in found):
        time.sleep(0.05)
    for pid in found:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGKILL)
    return found


def processes_in(folder: Path) -> list[int]:
    """The ids of processes whose working folder or program lies inside ``folder``."""
    try:
        target = folder.resolve()
        entries = list(PROC.iterdir())
    except OSError:
        return []
    return [int(entry.name) for entry in entries if entry.name.isdigit() and lives_in(entry, target)]


def lives_in(entry: Path, target: Path) -> bool:
    """Whether the process at ``entry`` works in, or runs a program from, ``target``."""
    for link in ("cwd", "exe"):
        try:
            place = (entry / link).readlink()
        except OSError:
            continue
        if place.is_relative_to(target):
            return True
    return False


def alive(pid: int) -> bool:
    """Whether ``pid`` still runs and is not a zombie waiting for its parent."""
    try:
        stat = (PROC / str(pid) / "stat").read_text()
    except OSError:
        return False
    fields = stat.rpartition(")")[2].split()
    return bool(fields) and fields[0] != "Z"


def spared(pid: int) -> bool:
    """Whether ``pid`` must never be ended: this process, one above it, or tmux."""
    return pid == os.getpid() or pid in ancestors(os.getpid()) or is_tmux(pid) or is_tmux(parent_of(pid))


def parent_of(pid: int) -> int:
    """The parent's process id, or 0 when the kernel no longer shows it."""
    try:
        stat = (PROC / str(pid) / "stat").read_text()
    except OSError:
        return 0
    fields = stat.rpartition(")")[2].split()
    return int(fields[1]) if len(fields) > 1 and fields[1].isdigit() else 0


def ancestors(pid: int) -> set[int]:
    """Every process above ``pid``, up to the first process."""
    found: set[int] = set()
    parent = parent_of(pid)
    while parent > 1 and parent not in found:
        found.add(parent)
        parent = parent_of(parent)
    return found


def is_tmux(pid: int) -> bool:
    """Whether ``pid`` runs a tmux program."""
    if pid <= 0:
        return False
    try:
        raw = (PROC / str(pid) / "cmdline").read_bytes()
    except OSError:
        return False
    return Path(raw.split(b"\0", 1)[0].decode(errors="replace")).name.startswith("tmux")
