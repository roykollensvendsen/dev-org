"""The suite guard refuses every kill of the operator's shared tmux server (t-GH-688).

The 11 December 2026 incident: the delivery-session reconciler matched tmux
sessions by the ``devorg-`` prefix, killed the operator's ``devorg-work``
session, and the tmux server's exit took the whole session group
(``claude-code-work`` included) down. The mechanism now makes that
structurally impossible (dedicated ``-L devorg-tmux`` server, ownership
marker, engine ``TMUX_TMPDIR`` isolation), and this suite guard is the
backstop that refuses the kill commands themselves when a test — or dev-org
code under test — tries to run them against the shared socket.

The guard (``conftest._refuse_shared_tmux_kills``) is an audit hook in the
spirit of #642: it fires in-process at the moment the call is made, so a test
cannot reach a real tmux server, whether it drives the kill directly or
through a subprocess. These tests prove the hook refuses the whole kill
vocabulary of the criterion (``tmux kill-server``, ``pkill tmux`` and
``kill -9``-style SIGKILL against a tmux process), allows the isolated
``-S``/``-L`` throwaway sockets the tests themselves use, and never
over-reaches onto a pid that is not tmux.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import _tmux_guard
import conftest
import pytest

if TYPE_CHECKING:
    from pathlib import Path

#: The error a dead or gone pid's ``/proc/<pid>/cmdline`` read raises.
_GONE_PID = OSError("no such process")


class _FakeProc:
    """A stand-in for the guard's ``/proc/<pid>/cmdline`` read.

    The audit hook reads a process's command line from ``/proc/<pid>/cmdline``
    to decide whether a SIGKILL targets tmux. ``conftest.Path`` is routed at
    this stand-in so a test proves the decision without a real tmux process:
    the read returns a fixed command line, or raises ``OSError`` when a test
    wants the pid to look gone.
    """

    def __init__(self, cmdline: str) -> None:
        self.cmdline = cmdline
        self.raise_oserror = False

    def read_bytes(self) -> bytes:
        if self.raise_oserror:
            raise _GONE_PID
        return self.cmdline.encode("utf-8")


def _point_proc_at(monkeypatch: pytest.MonkeyPatch, fake: _FakeProc) -> None:
    """Route the guard's ``/proc/<pid>/cmdline`` read at a fixed command line."""
    monkeypatch.setattr(conftest, "Path", lambda _path: fake)


@pytest.mark.parametrize(
    "command",
    [
        ["tmux", "kill-server"],
        ["tmux", "-L", "default", "kill-server"],
        ["pkill", "tmux"],
        ["pkill", "-9", "tmux"],
        ["killall", "tmux"],
        ["/usr/bin/pkill", "-KILL", "tmux"],
    ],
)
def test_a_shared_tmux_server_kill_is_refused_in_process(
    command: list[str], request: pytest.FixtureRequest
) -> None:
    """The audit hook refuses ``tmux kill-server``/``pkill tmux`` at spawn time.

    ``subprocess.Popen`` fires the ``subprocess.Popen`` audit event in this
    process; the hook raises a ``PermissionError`` before any child starts, so
    the shared server is never reached even when the caller would swallow an
    error. A ``tmux`` call without ``-S`` is refused first by the socket guard
    of issue #5764, whose record this test takes so the refusal is its point.
    """
    with pytest.raises((PermissionError, RuntimeError)):
        subprocess.Popen(command)
    assert _tmux_guard.take_refusals(request.node.nodeid) == (
        [" ".join(command)] if command[0] == "tmux" else []
    )


@pytest.mark.parametrize(
    "command",
    [
        ["kill", "-9", "1234", "tmux"],
        ["kill", "-KILL", "1234", "tmux"],
        ["kill", "-s", "9", "1234", "tmux"],
        ["kill", "--signal", "SIGKILL", "1234", "tmux"],
    ],
)
def test_a_kill_9_style_tmux_kill_is_refused(command: list[str]) -> None:
    """``kill -9``-style subprocess kills against tmux are refused too (t-GH-688)."""
    with pytest.raises(PermissionError):
        subprocess.Popen(command)


def test_a_plain_term_kill_not_naming_tmux_is_left_alone() -> None:
    """A non-SIGKILL kill, or one that names no tmux, is not dev-org's to police."""
    command = ["kill", "-TERM", "1234"]
    assert not conftest.mentions_tmux(command)
    assert not conftest.is_sigkill(command)


def test_a_folder_with_tmux_in_its_name_is_not_tmux() -> None:
    """A kill run inside a workspace named for a tmux issue is not a tmux kill.

    The delivery for issue #1220 ran in a folder with tmux in its name, and the
    guard refused every SIGKILL and pkill whose command line named that folder.
    """
    folder = "/state/work/1220-a-days-old-tmux-leftover-never"
    assert not conftest.mentions_tmux(["pkill", "-f", f"^bash {folder}/scripts/night-watch.sh$"])
    assert not conftest.mentions_tmux(["bash", "-c", f"sleep 60 & echo $! > {folder}/child.pid; wait"])
    assert conftest.mentions_tmux(["bash", "-c", f"cd {folder} && tmux kill-server"])
    assert conftest.mentions_tmux(["/usr/bin/tmux", "kill-server"])


def test_an_isolated_socket_target_is_allowed(tmp_path: Path) -> None:
    """The throwaway ``-S``/``-L`` sockets the tests use pass the isolation check.

    ``isolated_tmux`` and the private-server tests all name their own socket
    with ``-S <path>`` or ``-L <server>``; only a kill with *no* isolated
    target is refused.
    """
    socket = str(tmp_path / "og.sock")
    assert conftest.isolated_socket(["tmux", "-S", socket, "kill-server"])
    assert conftest.isolated_socket(["tmux", "-L", "devorg-tmux", "kill-server"])
    assert not conftest.isolated_socket(["tmux", "kill-server"])


def test_a_sigkill_of_a_non_tmux_pid_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    """``os.kill`` SIGKILL is refused only when the target's command line is tmux.

    A pid whose command line is not tmux — dev-org's own engine clean-up stops
    engine processes, never tmux — is not the shared server, so it passes.
    """
    _point_proc_at(monkeypatch, _FakeProc("opencode serve --port 3000\0"))
    conftest.refuse_tmux_pid_kill(999)  # must not raise


def test_a_sigkill_of_a_tmux_pid_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """``os.kill``/``os.killpg`` SIGKILL against a tmux process is refused.

    This is the Python form of ``kill -9 <pid>``: a SIGKILL that would otherwise
    take the shared server down. The command line is read from the fake
    ``/proc`` stand-in, so no real process is involved.
    """
    _point_proc_at(monkeypatch, _FakeProc("tmux new-session -d -s devorg-work\0"))
    with pytest.raises(PermissionError):
        conftest.refuse_tmux_pid_kill(4242)


def test_a_pid_without_a_readable_command_line_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """A pid we cannot prove is tmux passes: the guard never guesses a kill wrong."""
    fake = _FakeProc("unreachable")
    fake.raise_oserror = True
    _point_proc_at(monkeypatch, fake)
    # A cmdline read that fails must not raise from the guard.
    conftest.refuse_tmux_pid_kill(99999)
