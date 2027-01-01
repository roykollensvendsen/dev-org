"""The tick tidies dev-org's own ``devorg`` session even when it is unmarked (issue #5170).

On 27.12 the ``devorg`` session on dev-org's dedicated server carried no
session mark, while every delivery window in it carried dev-org's window mark.
The tick read the session as the operator's and closed none of the 1820 leaked
windows. The dedicated server holds nothing of the operator's, so the tick now
marks such a session once and tidies it; the default server is still left alone.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import tempfile
from typing import TYPE_CHECKING

import pytest

from dev_org.core.run.sessions.tmux import DEVORG_TMUX_SERVER, TmuxSessions
from dev_org.core.run.sessions.tmux.claim import claim_dedicated_session
from dev_org.service.loop import tmux_view
from dev_org.service.loop.loop_wiring import tmux as loop_tmux

if TYPE_CHECKING:
    from collections.abc import Iterator

#: A finished delivery's issue, and a running one's.
_FINISHED = 4101
_RUNNING = 4102

#: The loop's tick, by the name the loop wires it under.
_TICK = "_tmux_tick"


@pytest.fixture
def dedicated_server(monkeypatch: pytest.MonkeyPatch) -> Iterator[pathlib.Path]:
    """A throwaway ``devorg-tmux`` server in a short folder of its own; yields its socket."""
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    folder = tempfile.mkdtemp(prefix="dt-", dir="/tmp")
    monkeypatch.setenv("TMUX_TMPDIR", folder)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.delenv("TMUX_PANE", raising=False)
    socket = pathlib.Path(folder) / f"tmux-{os.getuid()}" / DEVORG_TMUX_SERVER
    socket.parent.mkdir(mode=0o700)
    monkeypatch.setattr(TmuxSessions, "_run", staticmethod(lambda command: _on_socket(socket, command)))
    yield socket
    if socket.exists():
        subprocess.run(["tmux", "-S", str(socket), "kill-server"], capture_output=True, check=False)
    shutil.rmtree(folder, ignore_errors=True)


def _on_socket(socket: pathlib.Path, command: list[str]) -> tuple[int, str]:
    """Run the tick's ``tmux -L devorg-tmux`` command on the test's own socket instead."""
    assert command[:3] == ["tmux", "-L", DEVORG_TMUX_SERVER], command
    done = subprocess.run(
        ["tmux", "-S", str(socket), *command[3:]], capture_output=True, text=True, check=False
    )
    return done.returncode, done.stdout + done.stderr


def _tmux(socket: pathlib.Path, *args: str) -> str:
    """Run one tmux command on the test's own socket and return what it printed."""
    done = subprocess.run(["tmux", "-S", str(socket), *args], capture_output=True, text=True, check=True)
    return done.stdout


def _lay_unmarked_session(socket: pathlib.Path) -> None:
    """An unmarked ``devorg`` session holding a marked delivery window per issue."""
    _tmux(socket, "new-session", "-d", "-s", "devorg", "-n", "status")
    for issue in (_FINISHED, _RUNNING):
        window = _tmux(
            socket, "new-window", "-d", "-P", "-F", "#{window_id}", "-t", "=devorg", "-n", str(issue)
        )
        target = f"devorg:{window.strip()}"
        _tmux(socket, "set-window-option", "-t", target, "@devorg", "1")
        _tmux(socket, "set-window-option", "-t", target, "@devorg_issue", str(issue))


def test_one_tick_tidies_an_unmarked_session_on_the_dedicated_server(
    dedicated_server: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After one tick only the running issue's window is left, and the session is marked."""
    _lay_unmarked_session(dedicated_server)
    monkeypatch.setattr(tmux_view, "overview_view_command", lambda: "sleep 60")
    monkeypatch.setattr(tmux_view, "log_window_command", lambda: "sleep 60")
    monkeypatch.setattr(loop_tmux, "_tmux_tick_issues", lambda: [_RUNNING])
    getattr(loop_tmux, _TICK)()
    issues = _tmux(dedicated_server, "list-windows", "-t", "=devorg", "-F", "#{@devorg_issue}").split()
    assert issues == [str(_RUNNING)]
    assert _tmux(dedicated_server, "show-options", "-v", "-q", "-t", "devorg", "@devorg").strip() == "1"


def test_the_delivery_window_count_falls_on_the_first_tick(
    dedicated_server: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The count the doctor reads is two before the first tick and one after it, as after a restart."""
    _lay_unmarked_session(dedicated_server)
    monkeypatch.setattr(tmux_view, "overview_view_command", lambda: "sleep 60")
    monkeypatch.setattr(tmux_view, "log_window_command", lambda: "sleep 60")
    monkeypatch.setattr(loop_tmux, "_tmux_tick_issues", lambda: [_RUNNING])
    counter = TmuxSessions(server=DEVORG_TMUX_SERVER)
    before = counter.delivery_window_count()
    getattr(loop_tmux, _TICK)()
    assert (before, counter.delivery_window_count()) == (2, 1)


class _UnmarkedSession:
    """A tmux double: an unmarked ``devorg`` session whose windows carry dev-org's mark."""

    def __init__(self) -> None:
        """Remember every command, so a test can see nothing was changed."""
        self.commands: list[list[str]] = []

    def run(self, command: list[str]) -> tuple[int, str]:
        """Answer: the session exists, has no session mark, and its windows are marked."""
        self.commands.append(command)
        if "show-options" in command:
            return 0, ""
        if "list-windows" in command:
            return 0, "1\n1\n"
        return 0, ""


def test_the_operators_default_server_is_never_claimed() -> None:
    """On the default server an unmarked session stays the operator's, whatever its windows carry."""
    tmux = _UnmarkedSession()
    assert claim_dedicated_session(TmuxSessions(run=tmux.run), None) == []
    assert not [c for c in tmux.commands if "set-option" in c]


def test_the_dedicated_server_claims_an_unmarked_session_with_marked_windows() -> None:
    """On ``devorg-tmux`` the same session gets dev-org's session mark."""
    tmux = _UnmarkedSession()
    assert (
        claim_dedicated_session(TmuxSessions(run=tmux.run, server=DEVORG_TMUX_SERVER), DEVORG_TMUX_SERVER)
        == []
    )
    marks = [c for c in tmux.commands if "set-option" in c]
    assert marks == [["tmux", "-L", DEVORG_TMUX_SERVER, "set-option", "-t", "=devorg:", "@devorg", "1"]]
