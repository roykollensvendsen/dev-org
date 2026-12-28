"""Find and end the tmux servers a test of this suite started (issue #5412).

``dev-org attach`` starts a tmux server with ``tmux new-session -d``. The
server leaves its client behind and lives on after the test, holding its
temporary folder open: 488 of them were found on 28 December. A server keeps
the environment of the client that started it, so it still carries the
suite's process mark and the name of the test pytest was running. That is
how one is told apart from the operator's servers, which carry neither.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from _process_guard import MARK

if TYPE_CHECKING:
    from collections.abc import Iterator

_PROC = Path("/proc")

#: How long a server may take to go after it was asked to.
_GRACE_SECONDS = 2.0


def environ_of(entry: Path) -> dict[str, str]:
    """A process's environment, or nothing when it is gone or not readable."""
    try:
        raw = (entry / "environ").read_bytes()
    except OSError:
        return {}
    pairs = (item.decode(errors="replace").partition("=") for item in raw.split(b"\0") if item)
    return {key: value for key, _, value in pairs}


def is_tmux(entry: Path) -> bool:
    try:
        return (entry / "comm").read_text(encoding="utf-8").startswith("tmux")
    except OSError:
        return False


def _started_by(environ: dict[str, str], test: str, mark: str) -> bool:
    if environ.get(MARK) != mark:
        return False
    return environ.get("PYTEST_CURRENT_TEST", "").startswith(f"{test} (")


def servers_of(test: str) -> dict[int, dict[str, str]]:
    """The tmux processes this suite process started while ``test`` ran, with their environments."""
    mark = os.environ.get(MARK, "")
    found: dict[int, dict[str, str]] = {}
    for entry in _PROC.iterdir():
        if not entry.name.isdigit() or not is_tmux(entry):
            continue
        environ = environ_of(entry)
        if _started_by(environ, test, mark):
            found[int(entry.name)] = environ
    return found


def _alive(pid: int) -> bool:
    try:
        state = (_PROC / str(pid) / "stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()[0]
    except OSError, IndexError:
        return False
    return state != "Z"


def _gone_within_grace(pid: int) -> bool:
    deadline = time.monotonic() + _GRACE_SECONDS
    while _alive(pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def _ask_to_end(environ: dict[str, str]) -> None:
    """Ask the server to end through its own socket, under the test's throwaway folder."""
    # Without TMUX_TMPDIR, tmux itself looks in the machine's /tmp.
    folder = Path(environ["TMUX_TMPDIR"]) if environ.get("TMUX_TMPDIR") else Path("/") / "tmp"
    socket = folder / f"tmux-{os.getuid()}" / "default"
    tmux = shutil.which("tmux")
    if tmux and socket.is_socket():
        subprocess.run([tmux, "-S", str(socket), "kill-server"], capture_output=True, check=False, timeout=10)


def end(pid: int, environ: dict[str, str]) -> None:
    """End one server: by its socket, and with a plain stop when the socket is gone."""
    _ask_to_end(environ)
    if _gone_within_grace(pid):
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    _gone_within_grace(pid)


def end_servers(test: str) -> list[int]:
    """End every tmux process ``test`` left running, and return their pids."""
    found = servers_of(test)
    for pid, environ in found.items():
        end(pid, environ)
    return sorted(found)


@pytest.fixture(autouse=True)
def no_tmux_server_is_left_running(request: pytest.FixtureRequest) -> Iterator[None]:
    """End and fail a test that left a tmux server of its own running, naming it.

    The suite's conftest takes this fixture in, so it runs after every test.
    """
    yield
    left = end_servers(request.node.nodeid)
    if left:
        test = request.node.nodeid
        pytest.fail(f"{test} left tmux running (pids {left}); end the server its command started")
