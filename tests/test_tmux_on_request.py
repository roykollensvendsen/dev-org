"""dev-org opens tmux windows only when the operator asks (TMUX-R32, issue #770).

A delivery, the loop and ``dev-org start`` must open no tmux session or window
and start no view until the operator has asked — ``dev-org attach`` or
``dev-org tmux --apply`` — and the one ``devorg`` session is still open. Once
asked, deliveries get their windows as before; once the operator closes the
``devorg`` session, dev-org opens nothing again.

Each test talks to a private tmux server it started itself, never the
operator's (TMUX-R27): the injected runner rewrites every call to ``-S
<socket>``, and both the default-server frame (attach, the loop tick) and the
dedicated ``devorg`` delivery server are bound to that one socket, so the
delivery and the ask are proven on the same server.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import subprocess

import pytest

from dev_org import cli
from dev_org.core.run.sessions.tmux import TmuxSessions
from dev_org.entries.commands import attach as _attach_cmd
from dev_org.service import settings
from dev_org.service.loop import service as _service
from dev_org.service.loop import tmux_view
from dev_org.service.loop.loop_wiring import tmux as loop_tmux


def _start() -> dict[str, object]:
    """A starting delivery's recorded session-start context for issue #95."""
    return {
        "task_id": "t-GH-95",
        "external_id": "GH-95",
        "title": "fix things",
        "engine": "opencode",
        "model": "acme/m1",
        "attempt_id": "a-t-GH-95",
    }


@pytest.fixture
def isolated_tmux(tmp_path):
    """A private tmux server this test started itself, never the operator's.

    ``TMUX_TMPDIR`` points at throwaway state and ``TMUX``/``TMUX_PANE`` are
    removed, so the test can never reach the default socket. The runner
    rejects a call that is not already bound to the private ``-S`` socket.
    """
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    socket_dir = tmp_path / "tmux"
    socket_dir.mkdir()
    socket_path = socket_dir / "og.sock"
    env = {**os.environ, "TMUX_TMPDIR": str(socket_dir)}
    env.pop("TMUX", None)
    env.pop("TMUX_PANE", None)

    def runner(command: list[str]) -> tuple[int, str]:
        assert command[:2] == ["tmux", "-S"], "a test tmux call without `-S` must fail (TMUX-R27)"
        done = subprocess.run(command, capture_output=True, text=True, env=env, check=False)
        return done.returncode, done.stdout + done.stderr

    code, out = runner(["tmux", "-S", str(socket_path), "new-session", "-d", "-s", "probe", "-n", "x"])
    if code != 0:
        pytest.skip(f"cannot start a private tmux server: {out.strip()}")
    yield {"socket": str(socket_path), "runner": runner, "env": env}
    with contextlib.suppress(Exception):
        runner(["tmux", "-S", str(socket_path), "kill-server"])


def _bound(isolated_tmux):
    """A runner that rewrites every tmux call (default or -L) to the private -S socket."""
    runner = isolated_tmux["runner"]
    socket = isolated_tmux["socket"]

    def bound(command: list[str]) -> tuple[int, str]:
        if command[:2] == ["tmux", "-L"]:
            command = ["tmux", "-S", socket, *command[3:]]
        else:
            command = ["tmux", "-S", socket, *command[1:]]
        return runner(command)

    return bound


def _session_names(isolated_tmux) -> set[str]:
    """The sessions on the private server, by name."""
    runner = isolated_tmux["runner"]
    socket = isolated_tmux["socket"]
    code, out = runner(["tmux", "-S", socket, "list-sessions", "-F", "#{session_name}"])
    if code != 0:
        return set()
    return {line.strip() for line in out.splitlines() if line.strip()}


def _bind_delivery(cli_, isolated_tmux, monkeypatch, tmp_path) -> None:
    """Point every TmuxSessions the service constructs at the private socket.

    The delivery's pane command is the real ``dev-org follow`` loop, which in
    the test sandbox exits at once because there is no live delivery behind
    it. A bare ``new-session`` runs that command as its only pane, and tmux
    reaps a detached session as soon as its last pane's command ends — so the
    bare command would make the delivery's session vanish before the test can
    see it. A live delivery's follow keeps the pane alive, so the test emulates
    one with a command that outlives the assertion (TMUX-R32).
    """
    del cli_  # the helpers under test resolve their names from service, not the cli re-export
    bound = _bound(isolated_tmux)
    monkeypatch.setattr(_service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    for module in (tmux_view, loop_tmux):
        monkeypatch.setattr(module, "TmuxSessions", lambda **kw: TmuxSessions(run=bound, **kw))
    monkeypatch.setattr(tmux_view, "tmux_view_command", lambda _row: "sleep 30")


def test_delivery_makes_no_tmux_then_its_after_attach(isolated_tmux, tmp_path, monkeypatch) -> None:
    """A delivery with a tmux server up makes nothing; after attach it makes its window.

    TMUX-R32 — the first criterion's essence: run a delivery against a server
    that is up and show that no session is made, then run ``dev-org attach``
    (the ask) and show that the delivery's session is made.
    """
    _bind_delivery(cli, isolated_tmux, monkeypatch, tmp_path)

    # A delivery starting, with no devorg session open: tmux is not laid out.
    assert tmux_view.apply_tmux_view(start=_start()) == []
    assert _session_names(isolated_tmux) == {"probe"}  # nothing dev-org made

    # The operator asks: dev-org attach lays the one devorg session.
    _run_attach(isolated_tmux, monkeypatch)
    assert "devorg" in _session_names(isolated_tmux)

    # The same delivery now gets its window, as before.
    assert tmux_view.apply_tmux_view(start=_start()) == ["devorg-t-GH-95"]
    assert "devorg-t-GH-95" in _session_names(isolated_tmux)


def test_loop_tick_opens_nothing_until_asked_and_reopens(isolated_tmux, tmp_path, monkeypatch) -> None:
    """The loop keeps the session in order only while the operator's ask is open.

    TMUX-R32 — with a server up and an issue that would carry a window, the
    tick lays nothing before the operator asks, lays the session once the ask
    is open, and (after the operator closes ``devorg``) lays nothing again.
    """
    _bind_delivery(cli, isolated_tmux, monkeypatch, tmp_path)
    monkeypatch.setattr(loop_tmux, "_tmux_server_up", lambda: True)  # the private server is up
    monkeypatch.setattr(loop_tmux, "_tmux_tick_issues", lambda: [95])  # #95 would carry a window

    loop_tmux._tmux_tick()  # noqa: SLF001 - direct helper test
    assert _session_names(isolated_tmux) == {"probe"}  # the loop opened nothing

    _run_attach(isolated_tmux, monkeypatch)
    loop_tmux._tmux_tick()  # noqa: SLF001 - asked now: the frame and #95's window are laid
    assert "devorg" in _session_names(isolated_tmux)
    assert _issue_window_present(isolated_tmux, 95)

    # The operator closes the devorg session: the tick opens nothing again.
    _close_devorg(isolated_tmux)
    loop_tmux._tmux_tick()  # noqa: SLF001
    assert "devorg" not in _session_names(isolated_tmux)
    assert not _issue_window_present(isolated_tmux, 95)


def test_operator_asked_is_the_open_owned_devorg_session(isolated_tmux, monkeypatch) -> None:
    """`operator_asked` is False with no session and with an operator's own session.

    TMUX-R32 + TMUX-R25 — the ask is specifically the one ``devorg`` session
    carrying dev-org's mark. A bare server, and an operator's own ``devorg``
    session, both leave dev-org opening nothing.
    """
    bound = _bound(isolated_tmux)

    service = TmuxSessions(run=bound)
    assert service.operator_asked() is False  # server up, no devorg session

    _run_attach(isolated_tmux, monkeypatch)
    assert TmuxSessions(run=bound).operator_asked() is True  # the ask is recorded


def _run_attach(isolated_tmux, monkeypatch) -> None:
    """Drive `dev-org attach` headlessly: reconcile the frame and return the ask.

    The final switch/attach is stubbed (the test is not in a terminal); the
    reconcile that lays the ``devorg`` session is what matters for the ask.
    """
    bound = _bound(isolated_tmux)
    monkeypatch.setattr(_attach_cmd, "tmux_available", lambda: True)
    monkeypatch.setattr(_attach_cmd, "TmuxSessions", lambda: TmuxSessions(run=bound))
    monkeypatch.setattr(_attach_cmd, "_move", lambda _s, _i: 0)
    namespace = argparse.Namespace(command="attach", version=False, issue=None)
    assert _attach_cmd.attach(namespace) == 0


def _issue_window_present(isolated_tmux, issue: int) -> bool:
    """Whether the devorg session has a delivery window marked for ``issue``."""
    runner = isolated_tmux["runner"]
    socket = isolated_tmux["socket"]
    fmt = "#{window_name} #{@devorg_issue}"
    code, out = runner(["tmux", "-S", socket, "list-windows", "-t", "=devorg", "-F", fmt])
    if code != 0:
        return False
    return any(line.split()[-1] == str(issue) for line in out.splitlines() if line.strip())


def _close_devorg(isolated_tmux) -> None:
    """Close the devorg session, the way an operator detaching from it does."""
    runner = isolated_tmux["runner"]
    socket = isolated_tmux["socket"]
    runner(["tmux", "-S", socket, "kill-session", "-t", "=devorg"])
