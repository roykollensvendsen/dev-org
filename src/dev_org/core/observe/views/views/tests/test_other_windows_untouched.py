"""One delivery's start or end leaves every other delivery's window alone (TMUX-R24, issue #6328).

A tmux pass that redrew or closed the wrong window would hide a running
delivery from the operator. These tests run the same calls the real flow
makes: a start lays the frame and opens its issue's window, as
``dev-org start`` does, and the loop's tick puts the session in order with
the live issues, which is how a delivery's window goes when it ends. Each
test starts its own tmux server and names its socket with ``-S`` in every
call (TMUX-R27), and reads the other window back from tmux before and after.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org.core.run.sessions.tmux import TmuxSessions
from dev_org.core.run.sessions.tmux.names import window_target

if TYPE_CHECKING:
    from collections.abc import Iterator

#: What tmux says about one pane: its id, index, process and start command.
PANE_FORMAT = "#{pane_id}|#{pane_index}|#{pane_pid}|#{pane_start_command}"

#: The two deliveries: one already running, one that starts or ends beside it.
FIRST, SECOND = 13, 14


class PrivateTmux:
    """A tmux server this test started, with every call it was sent."""

    def __init__(self, socket: str, env: dict[str, str]) -> None:
        """Bind to one socket and an environment without the operator's session."""
        self.socket = socket
        self.env = env
        self.sent: list[list[str]] = []

    def run(self, command: list[str]) -> tuple[int, str]:
        """Run one command on this server's own socket, never another's (TMUX-R27)."""
        full = ["tmux", "-S", self.socket, *command[1:]]
        self.sent.append(full)
        done = subprocess.run(full, capture_output=True, text=True, env=self.env, check=False)
        return done.returncode, done.stdout + done.stderr


@pytest.fixture
def private_tmux() -> Iterator[PrivateTmux]:
    """A throwaway tmux server, gone again when the test ends.

    The socket lies in a short folder under ``/tmp``: a socket path has a
    length limit of about 100 characters, which a pytest folder passes.
    """
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    socket_dir = Path(tempfile.mkdtemp(prefix="dow-", dir=os.sep + "tmp"))
    env = {**os.environ, "TMUX_TMPDIR": str(socket_dir)}
    env.pop("TMUX", None)
    env.pop("TMUX_PANE", None)
    server = PrivateTmux(str(socket_dir / "others.sock"), env)
    code, out = server.run(["tmux", "new-session", "-d", "-s", "probe", "-n", "x"])
    assert code == 0, f"cannot start a private tmux server: {out.strip()}"
    yield server
    server.run(["tmux", "kill-server"])
    shutil.rmtree(socket_dir, ignore_errors=True)


def _start(service: TmuxSessions, issue: int) -> str:
    """Start one delivery as ``dev-org start`` does: the frame, then its own window."""
    assert service.ensure_devorg_frame() == []
    window_id, diagnostics = service.ensure_issue_window(issue)
    assert diagnostics == []
    assert window_id is not None
    return window_id


def _tick(service: TmuxSessions, live: list[int]) -> None:
    """One pass of the loop's tick, with the issues that still have a live attempt."""
    _windows, diagnostics = service.reconcile(live)
    assert diagnostics == []


def _running_first(service: TmuxSessions) -> str:
    """The first delivery's window, drawn and split as a running view leaves it."""
    first = _start(service, FIRST)
    assert service.write_window_drawn(first, "running", "●", drawn_at=1_700_000_000) == []
    code, out = service.run(["tmux", "split-window", "-d", "-t", window_target(first)])
    assert code == 0, out
    code, out = service.run(
        ["tmux", "set-option", "-w", "-t", window_target(first), "@devorg_need", "answer"]
    )
    assert code == 0, out
    return first


def _picture(service: TmuxSessions, window_id: str) -> dict[str, str]:
    """One window's name, index, options and panes, read back from tmux."""
    target = window_target(window_id)
    calls = {
        "name": ["display-message", "-p", "-t", target, "#{window_name}|#{window_index}"],
        "options": ["show-options", "-w", "-t", target],
        "panes": ["list-panes", "-t", target, "-F", PANE_FORMAT],
    }
    picture: dict[str, str] = {}
    for key, call in calls.items():
        code, out = service.run(["tmux", *call])
        assert code == 0, out
        picture[key] = out
    return picture


def _window_ids(service: TmuxSessions) -> set[str]:
    """The id of every window the ``devorg`` session holds now."""
    code, out = service.run(["tmux", "list-windows", "-t", "=devorg", "-F", "#{window_id}"])
    assert code == 0, out
    return set(out.split())


def test_a_second_start_leaves_the_first_window_as_it_was(private_tmux: PrivateTmux) -> None:
    """TMUX-R24: the first window's name, options and panes stay the same."""
    service = TmuxSessions(run=private_tmux.run)
    first = _running_first(service)
    before = _picture(service, first)

    second = _start(service, SECOND)
    _tick(service, [FIRST, SECOND])

    assert second != first
    assert _picture(service, first) == before


def test_ending_one_of_two_closes_only_its_own_window(private_tmux: PrivateTmux) -> None:
    """TMUX-R24: the loop's tick after one delivery ended closes that window alone."""
    service = TmuxSessions(run=private_tmux.run)
    first = _running_first(service)
    second = _start(service, SECOND)
    before = _picture(service, first)
    others = _window_ids(service) - {second}

    _tick(service, [FIRST])

    assert second not in _window_ids(service)
    assert _window_ids(service) == others
    assert _picture(service, first) == before


def test_closing_one_window_by_hand_leaves_the_other(private_tmux: PrivateTmux) -> None:
    """TMUX-R24: closing one delivery's window by its issue keeps the other one whole."""
    service = TmuxSessions(run=private_tmux.run)
    first = _running_first(service)
    _start(service, SECOND)
    before = _picture(service, first)

    assert service.close_delivery_window(SECOND) == []

    assert service.delivery_window_id(SECOND) is None
    assert _picture(service, first) == before


def test_every_call_names_the_test_servers_own_socket(private_tmux: PrivateTmux) -> None:
    """TMUX-R27: every tmux call a start and an end make carries ``-S`` and this socket."""
    service = TmuxSessions(run=private_tmux.run)
    _running_first(service)
    _start(service, SECOND)
    _tick(service, [FIRST])

    assert len(private_tmux.sent) > 1
    wrong = [call for call in private_tmux.sent if call[:3] != ["tmux", "-S", private_tmux.socket]]
    assert wrong == []
