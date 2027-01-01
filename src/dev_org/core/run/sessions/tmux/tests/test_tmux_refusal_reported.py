"""A view problem never costs an attempt: tmux refusals are reported, not raised (TMUX-R29).

When tmux refuses to make a delivery's session, its window or its second
pane, dev-org writes one report naming the refusal and the delivery goes on
to its end. These tests run a real tmux server they started themselves, on a
socket named with ``-S`` in every call (TMUX-R27), and let a wrapper refuse
one tmux command the way a broken or full server would.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.core.run.sessions.tmux import DEVORG, TmuxSessions

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

#: What the refusing tmux answers, so a report can be checked to name it.
REFUSAL = "refused by the test: no space for a new session"


class PrivateTmux:
    """A tmux server this test started on its own socket, and every call made to it."""

    def __init__(self, folder: Path) -> None:
        """Bind to a socket in ``folder`` and an environment without ``TMUX``."""
        self.socket = str(folder / "refusal.sock")
        self.env = {**os.environ, "TMUX_TMPDIR": str(folder)}
        self.env.pop("TMUX", None)
        self.env.pop("TMUX_PANE", None)
        self.calls: list[list[str]] = []

    def send(self, command: list[str]) -> tuple[int, str]:
        """Run one tmux call on the private server; refuse any call without ``-S``."""
        if command[:3] != ["tmux", "-S", self.socket] or "TMUX" in self.env:
            msg = "a test tmux call must name its own socket with -S (TMUX-R27)"
            raise AssertionError(msg)
        self.calls.append(command)
        done = subprocess.run(command, capture_output=True, text=True, env=self.env, check=False)
        return done.returncode, done.stdout + done.stderr

    def service(
        self, refuse: str | None, view_command: str | None = None, history_command: str | None = None
    ) -> TmuxSessions:
        """A ``TmuxSessions`` bound to this server, whose tmux refuses the verb ``refuse``, if any."""

        def run(command: list[str]) -> tuple[int, str]:
            if command[1:2] == [refuse]:
                return 1, REFUSAL
            return self.send(["tmux", "-S", self.socket, *command[1:]])

        return TmuxSessions(run=run, view_command=view_command, history_command=history_command)

    def sessions(self) -> list[str]:
        """The names of the sessions on the private server."""
        code, out = self.send(["tmux", "-S", self.socket, "list-sessions", "-F", "#{session_name}"])
        return out.split() if code == 0 else []


@pytest.fixture
def private_tmux(tmp_path: Path) -> Iterator[PrivateTmux]:
    """Start a tmux server on a throwaway socket; close only its own sessions after."""
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    server = PrivateTmux(tmp_path)
    code, out = server.send(["tmux", "-S", server.socket, "new-session", "-d", "-s", "probe"])
    if code != 0:
        pytest.skip(f"cannot start a private tmux server: {out.strip()}")
    yield server
    # The server ends by itself once its last session is closed.
    for name in server.sessions():
        server.send(["tmux", "-S", server.socket, "kill-session", "-t", f"={name}"])


def _deliver(service: TmuxSessions, task: str, work: Callable[[], None]) -> list[str]:
    """Run a delivery the way the flow does: open its view, do the work, close its view.

    Returns every report the view wrote. A refusal that raised here would
    stop the work, which is what TMUX-R29 forbids.
    """
    name = f"devorg-{task}"
    _names, reports = service.apply([{"task_id": task, "status": "running"}])
    work()
    left = service.remove_ended(name)
    if left is not None:
        reports.append(f"{name}: {left}")
    return reports


def test_a_refused_window_is_reported_and_the_delivery_goes_on(private_tmux: PrivateTmux) -> None:
    """A refused ``new-session`` gives one report naming it; the work runs to its end."""
    service = private_tmux.service("new-session", view_command="dev-org follow")
    done: list[str] = []

    reports = _deliver(service, "t-GH-6214", lambda: done.append("ended"))

    assert done == ["ended"]
    assert reports == [f"devorg-t-GH-6214: cannot create session: {REFUSAL}"]
    assert "devorg-t-GH-6214" not in private_tmux.sessions()


def test_a_refused_delivery_window_in_devorg_is_reported_once(private_tmux: PrivateTmux) -> None:
    """In the one ``devorg`` session, a refused ``new-window`` is one report and no window."""
    service = private_tmux.service("new-window")
    _names, frame_reports = private_tmux.service(None).reconcile([])
    assert frame_reports == []

    window_id, reports = service.ensure_issue_window(6214)

    assert window_id is None
    assert reports == [f"{DEVORG}: cannot create the window for issue 6214: {REFUSAL}"]
    assert service.delivery_window_id(6214) is None


def test_a_refused_second_pane_keeps_one_pane(private_tmux: PrivateTmux) -> None:
    """A refused ``split-window`` keeps the window with its one view pane and one report."""
    service = private_tmux.service("split-window", view_command="sleep 600", history_command="sleep 600")

    _names, reports = service.apply([{"task_id": "t-GH-6214", "status": "running"}])

    assert reports == [f"devorg-t-GH-6214: cannot create history pane: {REFUSAL}"]
    code, panes = private_tmux.send(
        ["tmux", "-S", private_tmux.socket, "list-panes", "-t", "=devorg-t-GH-6214", "-F", "#{pane_id}"]
    )
    assert code == 0
    assert len(panes.split()) == 1


def test_the_refusal_tests_reach_only_their_own_server(private_tmux: PrivateTmux) -> None:
    """Every tmux call of a refused delivery names the private socket, with ``TMUX`` unset."""
    service = private_tmux.service("new-session", view_command="dev-org follow")

    _deliver(service, "t-GH-6214", lambda: None)

    assert private_tmux.calls
    assert all(call[:3] == ["tmux", "-S", private_tmux.socket] for call in private_tmux.calls)
    assert "TMUX" not in private_tmux.env
    with pytest.raises(AssertionError):
        private_tmux.send(["tmux", "list-sessions"])
