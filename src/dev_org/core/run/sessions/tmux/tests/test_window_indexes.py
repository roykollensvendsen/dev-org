"""Window 0 is ``status`` and window 1 is ``loop`` whatever ``base-index`` says (issue #6283).

TMUX-R2 fixes the two role windows at indices 0 and 1. Many operators set
``base-index 1``, and a session left to tmux's own numbering would then put
``status`` on 1 and ``loop`` on 2. Each test starts a throwaway tmux server on
its own ``-S`` socket (TMUX-R27), sets the global ``base-index``, puts the
``devorg`` session in order the way the loop's tick does, and gives the
server back its ``base-index`` as it found it.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import tempfile
from typing import TYPE_CHECKING

import pytest

from dev_org.core.run.sessions.tmux import DEVORG, TmuxSessions

if TYPE_CHECKING:
    from collections.abc import Iterator

#: What the role windows show in these tests: a pane that simply waits.
_WAIT = "sleep 60"


class Server:
    """A throwaway tmux server reached only through its own ``-S`` socket."""

    def __init__(self, socket: pathlib.Path) -> None:
        """Bind to ``socket`` with an environment that cannot lead to another server."""
        self.socket = str(socket)
        self.env = {**os.environ, "TMUX_TMPDIR": str(socket.parent)}
        self.env.pop("TMUX", None)
        self.env.pop("TMUX_PANE", None)
        self.seen: list[list[str]] = []

    def tmux(self, *args: str) -> tuple[int, str]:
        """Run one tmux command on this server's socket alone, and remember it."""
        argv = ["tmux", "-S", self.socket, *args]
        self.seen.append(argv)
        done = subprocess.run(argv, capture_output=True, text=True, env=self.env, check=False)
        return done.returncode, done.stdout + done.stderr

    def base_index(self) -> str:
        """The server's global ``base-index``, as tmux prints it."""
        return self.tmux("show-options", "-g", "-v", "base-index")[1].strip()

    def sessions(self) -> TmuxSessions:
        """dev-org's session service with every command sent to this socket."""
        commands = {"status": _WAIT, "loop": _WAIT}
        return TmuxSessions(run=lambda command: self.tmux(*command[1:]), window_commands=commands)

    def role_windows(self) -> list[tuple[str, str]]:
        """The ``devorg`` session's windows as ``(index, @devorg_view)``."""
        fmt = "#{window_index}|#{@devorg_view}"
        code, out = self.tmux("list-windows", "-t", f"={DEVORG}", "-F", fmt)
        assert code == 0, out
        rows = [line.partition("|") for line in out.splitlines() if line]
        return [(index, role) for index, _, role in rows]


@pytest.fixture
def server() -> Iterator[Server]:
    """A private server with a holding session, closed again when the test ends.

    The socket sits in a short folder of its own under ``/tmp``: a socket path
    has a short length limit, and a deep ``tmp_path`` would pass it and skip
    the test without a word.
    """
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    folder = pathlib.Path(tempfile.mkdtemp(prefix="wi-", dir="/tmp"))
    own = Server(folder / "wi.sock")
    code, out = own.tmux("new-session", "-d", "-s", "probe", "-n", "x")
    assert code == 0, f"cannot start a private tmux server: {out.strip()}"
    yield own
    own.tmux("kill-server")
    shutil.rmtree(folder, ignore_errors=True)


def _put_in_order_at(server: Server, base_index: str) -> list[tuple[str, str]]:
    """Put the session in order under ``base_index``, restore the old value, return the windows."""
    found = server.base_index()
    server.tmux("set-option", "-g", "base-index", base_index)
    try:
        windows, diagnostics = server.sessions().reconcile([])
    finally:
        server.tmux("set-option", "-g", "base-index", found)
    assert (windows, diagnostics) == ([], [])
    return server.role_windows()


def test_status_is_window_0_and_loop_window_1_at_base_index_1(server: Server) -> None:
    """The operator's common ``base-index 1`` still gives ``status`` at 0 and ``loop`` at 1."""
    assert _put_in_order_at(server, "1") == [("0", "status"), ("1", "loop")]


@pytest.mark.parametrize("base_index", ["0", "5"])
def test_status_is_window_0_and_loop_window_1_at_other_base_indexes(server: Server, base_index: str) -> None:
    """``base-index 0`` and ``base-index 5`` give the same two fixed windows."""
    assert _put_in_order_at(server, base_index) == [("0", "status"), ("1", "loop")]


def test_the_server_keeps_its_base_index_and_only_its_own_socket_is_used(server: Server) -> None:
    """The global ``base-index`` comes back as it was, and every command named this socket."""
    server.tmux("set-option", "-g", "base-index", "3")
    _put_in_order_at(server, "1")
    assert server.base_index() == "3"
    assert {argv[:3] for argv in map(tuple, server.seen)} == {("tmux", "-S", server.socket)}
    assert sorted(server.tmux("list-sessions", "-F", "#{session_name}")[1].split()) == [DEVORG, "probe"]
