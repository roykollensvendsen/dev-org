"""Fail the test that leaves a tmux server of its own running, and end it (issue #5412).

A command such as ``dev-org attach`` starts a tmux server on the test's
throwaway ``TMUX_TMPDIR``. Nothing ended them, and on 28.12 the machine held
488 of them. The fixture here notes the processes alive before each test;
afterwards each new tmux server this worker started is ended through its own
socket, never by a signal, and the test fails with the socket it left.
A server on the operator's own tmux folder is never touched (issue #330).
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING

import _child_process_guard
import _tmux_guard
import pytest

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator

_PROC = Path("/proc")

#: How long an ended server may take to leave the process table.
_GRACE_S = 10.0


def _socket_inodes(pid: int) -> set[str]:
    """The inodes of the sockets ``pid`` holds open."""
    try:
        links = [str(fd.readlink()) for fd in (_PROC / str(pid) / "fd").iterdir()]
    except OSError:
        return set()
    return {link[len("socket:[") : -1] for link in links if link.startswith("socket:[")}


def socket_of(pid: int) -> Path | None:
    """The path of the Unix socket ``pid`` listens on, or None when it holds none."""
    inodes = _socket_inodes(pid)
    try:
        rows = (_PROC / "net" / "unix").read_text().splitlines()[1:]
    except OSError:
        return None
    for row in rows:
        fields = row.split()
        if len(fields) >= 8 and fields[6] in inodes and fields[7].startswith("/"):
            return Path(fields[7])
    return None


def server_pid(socket: Path) -> int | None:
    """The process id of the tmux server that listens on ``socket``, or None.

    The socket file alone says nothing: tmux leaves it behind when its
    server ends, so an earlier server's file would hide a new one.
    """
    if not socket.exists():
        return None
    command = ["tmux", "-S", str(socket), "display-message", "-p", "#{pid}"]
    shown = subprocess.run(command, check=False, capture_output=True, text=True, timeout=10)
    answer = shown.stdout.strip()
    return int(answer) if shown.returncode == 0 and answer.isdigit() else None


def _is_operators(socket: Path) -> bool:
    """Whether ``socket`` lies in the tmux folder the operator had before the suite."""
    return socket.resolve().is_relative_to(_tmux_guard.operators_folder())


def end_server(socket: Path, pid: int) -> None:
    """End the server ``pid`` through its own ``socket`` and wait until it has exited."""
    if _is_operators(socket):
        return
    command = ["tmux", "-S", str(socket), "kill-server"]
    subprocess.run(command, check=False, capture_output=True, timeout=10)
    deadline = time.monotonic() + _GRACE_S
    while (_PROC / str(pid)).exists() and time.monotonic() < deadline:
        time.sleep(0.02)


def end_servers_in(folder: str | Path) -> None:
    """End every tmux server whose socket lies in ``folder``'s ``tmux-<uid>`` folder."""
    for socket in sorted((Path(folder) / f"tmux-{os.getuid()}").glob("*")):
        pid = server_pid(socket)
        if pid is not None:
            end_server(socket, pid)


def left_servers(before: Collection[int]) -> dict[int, Path]:
    """The tmux servers this worker started since ``before``, each with its socket."""
    found: dict[int, Path] = {}
    for pid in sorted(_child_process_guard.process_ids() - set(before)):
        if not _child_process_guard.is_tmux(_child_process_guard.command_line(pid)):
            continue
        socket = socket_of(pid) if _child_process_guard.started_by_worker(pid) else None
        if socket is not None and not _is_operators(socket):
            found[pid] = socket
    return found


def _running(pid: int) -> bool:
    """Whether ``pid`` still runs; a zombie has exited and only waits to be reaped."""
    try:
        state = (_PROC / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[0]
    except OSError, IndexError:
        return False
    return state not in ("Z", "X")


def still_running(found: dict[int, Path]) -> dict[int, Path]:
    """The servers of ``found`` that run on after the child guard's grace.

    A test that ended its server with ``kill-server`` returns before tmux
    has exited, so only a server still there after the grace was left.
    """
    deadline = time.monotonic() + _child_process_guard.GRACE_S
    left = {pid: socket for pid, socket in found.items() if _running(pid)}
    while left and time.monotonic() < deadline:
        time.sleep(0.02)
        left = {pid: socket for pid, socket in left.items() if _running(pid)}
    return left


def complaint(test: str, found: dict[int, Path]) -> str:
    """The failure that names the test and each tmux server it left running.

    Servers are counted by socket, not by process: while tmux starts its server
    it forks, and for a moment the parent and the daemonised child both hold the
    one socket. On the CI runner both were seen, which made one left server
    read as two (issue #5412).
    """
    listed = "; ".join(f"pid {pid} on {socket}" for pid, socket in found.items())
    servers = len(set(found.values()))
    return (
        f"{test} left {servers} tmux server(s) running: {listed}. They were ended through "
        "their sockets; end the server a command starts before the test returns (issue #5412)"
    )


@pytest.fixture(autouse=True)
def no_tmux_server_outlives_its_test(
    request: pytest.FixtureRequest, no_child_process_outlives_its_test: None
) -> Iterator[None]:
    """Fail a test whose own tmux server still runs once it is over, and end that server.

    It asks for the child process guard so that it runs first at teardown,
    and that guard then finds the server already gone.
    """
    del no_child_process_outlives_its_test
    before = _child_process_guard.process_ids()
    yield
    found = still_running(left_servers(before))
    for pid, socket in found.items():
        end_server(socket, pid)
    if found:
        pytest.fail(complaint(request.node.nodeid, found))
