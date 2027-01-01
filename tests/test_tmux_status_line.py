"""The bottom line of the ``devorg`` session says what needs the operator (issue #5614).

Nothing wrote the count into the session, and nothing told tmux to show it. The
tests here run the loop's own tick against a tmux server they started
themselves, and read the bottom row a person attached to the session sees.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.observe.views.views import windows
from dev_org.core.run.sessions.tmux import DEVORG_TMUX_SERVER, TmuxSessions
from dev_org.entries.cli import cli_view
from dev_org.entries.commands import status as status_module
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop import loop_control, tmux_view
from dev_org.service.loop.loop_wiring import tmux as loop_tmux

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

#: How long a pane or a client may take to draw what it was given.
_PATIENCE_S = 10.0

#: The loop's tick; private, as the loop is its only caller.
_TICK: Callable[[], None] = vars(loop_tmux)["_tmux_tick"]


@dataclass
class _Server:
    """A private tmux server, and every command dev-org sent to it."""

    socket: str
    env: dict[str, str]
    screen: Path
    sent: list[list[str]] = field(default_factory=list)
    refused: str = ""

    def tmux(self, *arguments: str) -> tuple[int, str]:
        """Run one command on this server's own socket, never another's (TMUX-R27)."""
        command = ["tmux", "-S", self.socket, *arguments]
        done = subprocess.run(command, capture_output=True, text=True, env=self.env, check=False)
        return done.returncode, done.stdout + done.stderr

    def run(self, command: list[str]) -> tuple[int, str]:
        """Answer dev-org's own command here, or refuse the option under test."""
        assert command[:3] == ["tmux", "-L", DEVORG_TMUX_SERVER]
        self.sent.append(command[3:])
        if self.refused and command[3] == "set-option" and self.refused in command:
            return 1, "tmux says no"
        return self.tmux(*command[3:])

    def read(self, *arguments: str) -> str:
        """The answer to one command that must succeed."""
        code, out = self.tmux(*arguments)
        assert code == 0, out
        return out

    def draw(self, *lines: str) -> None:
        """Have window 0 draw these rows the way ``dev-org status --watch`` does."""
        fresh = self.screen.with_suffix(".new")
        fresh.write_text(windows.in_place_frame(lines), encoding="utf-8")
        fresh.replace(self.screen)
        self.wait_for(lambda: self.read("capture-pane", "-p", "-t", "devorg:0").splitlines()[0], lines[0])

    def wait_for(self, seen: Callable[[], str], wanted: str) -> None:
        """Wait until ``seen`` gives ``wanted``, or fail with what it gave last."""
        until = time.monotonic() + _PATIENCE_S
        while (last := seen()) != wanted and time.monotonic() < until:
            time.sleep(0.05)
        assert last == wanted

    def writes(self) -> list[list[str]]:
        """The status line options dev-org has set since ``sent`` was last cleared."""
        return [c for c in self.sent if c[0] == "set-option" and ("status" in c[3] or "head" in c[3])]


@pytest.fixture
def socket_folder() -> Iterator[str]:
    """A short folder for the socket, whose path holds at most 107 bytes.

    A delivery's checks run in a deep scratch folder, where tmux refused to
    start and every test here was skipped.
    """
    with tempfile.TemporaryDirectory(prefix="dt-", dir="/tmp") as folder:
        yield folder


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, socket_folder: str) -> Iterator[_Server]:
    """A private server with the operator's session ``mine`` and dev-org's ``devorg``."""
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    env = {k: v for k, v in os.environ.items() if k not in {"TMUX", "TMUX_PANE"}}
    env |= {"TMUX_TMPDIR": socket_folder, "TERM": "screen", "LC_ALL": "C.UTF-8"}
    one = _Server(socket=f"{socket_folder}/s", env=env, screen=tmp_path / "screen")
    one.screen.write_text("", encoding="utf-8")
    code, out = one.tmux("-f", "/dev/null", "new-session", "-d", "-x", "100", "-y", "20", "-s", "mine")
    if code != 0:
        pytest.skip(f"cannot start a private tmux server: {out.strip()}")
    view = f"sh -c 'while :; do cat {one.screen}; sleep 0.1; done'"
    monkeypatch.setattr(tmux_view, "overview_view_command", lambda: view)
    monkeypatch.setattr(tmux_view, "log_window_command", lambda: "cat")
    monkeypatch.setattr(loop_tmux, "_tmux_server_up", lambda: True)
    monkeypatch.setattr(loop_tmux, "_tmux_tick_issues", list)
    monkeypatch.setattr(loop_tmux, "TmuxSessions", lambda **kwargs: TmuxSessions(run=one.run, **kwargs))
    TmuxSessions(
        run=one.run, server=DEVORG_TMUX_SERVER, window_commands={"status": view, "loop": "cat"}
    ).ensure_devorg_frame()
    yield one
    one.tmux("kill-server")


def _status_rows(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> list[str]:
    """What ``dev-org status`` prints for a board where two issues wait on the operator."""
    waiting = [
        BoardIssue(external_id=number, title="A choice", labels=frozenset({"needs:human"}), body="")
        for number in ("15", "16")
    ]
    monkeypatch.setattr(status_module, "_board", lambda _repo: waiting)
    monkeypatch.setattr(status_module, "_store", lambda: None)
    monkeypatch.setattr(loop_control, "STOP_MARKER", loop_control.STOP_MARKER.parent / "no-stop")
    capsys.readouterr()
    # The log is held down, so status ends with exit 3 (CLI-R18).
    assert cli.main(["status"]) == 3
    return capsys.readouterr().out.splitlines()


def test_the_bottom_row_shows_line_one_of_dev_org_status(
    server: _Server, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: a person attached to ``devorg`` reads line 1 of ``dev-org status``, word for word."""
    rows = _status_rows(monkeypatch, capsys)
    assert rows[0].endswith("2 need you")
    server.draw(*rows[:15])
    _TICK()
    assert server.read("show-options", "-v", "-t", "devorg", "@devorg_head") == f"{rows[0]}\n"

    # A client inside the operator's pane is the terminal a person would look at.
    attach = f"exec env -u TMUX tmux -S {server.socket} attach -t =devorg"
    server.read("set-option", "-t", "mine", "status", "off")
    server.read("respawn-pane", "-k", "-t", "mine:", attach)
    shown = rows[0] + " "

    def bottom() -> str:
        return server.read("capture-pane", "-p", "-t", "mine:").splitlines()[-1][: len(shown)]

    server.wait_for(bottom, shown)


def test_changed_words_are_shown_and_unchanged_ones_not_written(server: _Server) -> None:
    """AC2: the next tick shows a new line 1, and writes nothing while it stands."""
    server.draw("LOOP PAUSED: at least 12 need you")
    _TICK()
    server.sent.clear()
    _TICK()
    assert server.writes() == []

    server.draw("1 needs you")
    _TICK()
    assert server.writes() == [["set-option", "-t", "=devorg:", "@devorg_head", "1 needs you"]]
    drawn = server.read("display-message", "-p", "-t", "devorg:", "#{T:status-left}")
    assert drawn == "1 needs you \n"


def test_words_that_are_not_line_one_are_never_shown(server: _Server) -> None:
    """A shell's error in window 0 leaves the last known count standing."""
    server.draw("2 need you")
    _TICK()
    server.draw("sh: dev-org: command not found")
    _TICK()
    assert server.read("show-options", "-v", "-t", "devorg", "@devorg_head") == "2 need you\n"


def test_only_the_devorg_session_is_changed_and_a_refusal_is_reported(
    server: _Server, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC3: ``mine`` and the global options stay as they were; a refusal is said, not raised."""

    def others() -> list[str]:
        return [
            server.read("show-options", "-t", "mine"),
            server.read("show-options", "-g"),
            server.read("show-options", "-g", "-w"),
            server.read("show-options", "-s"),
            server.read("display-message", "-p", "-t", "mine:", "#{T:status-left}"),
        ]

    before = others()
    server.draw("2 need you")
    server.refused = "@devorg_head"
    capsys.readouterr()
    _TICK()
    assert "dev-org tmux: devorg: cannot set @devorg_head: tmux says no" in capsys.readouterr().err

    server.refused = ""
    _TICK()
    assert server.read("show-options", "-v", "-t", "devorg", "@devorg_head") == "2 need you\n"
    assert others() == before


@pytest.mark.parametrize("alarm", ["", *(words for _name, words in cli_view.ALARMS)])
@pytest.mark.parametrize("complete", [True, False])
@pytest.mark.parametrize("count", [0, 1, 12])
def test_every_form_of_line_one_is_known(alarm: str, count: int, *, complete: bool) -> None:
    """Each alarm and count ``dev-org status`` can open with is taken from window 0."""
    line = alarm + cli_view.needed_count(count, complete=complete)
    sent: list[list[str]] = []

    def run(command: list[str]) -> tuple[int, str]:
        sent.append(command)
        answers = {"list-windows": "@1|0|status|\n", "capture-pane": f"{line}\nread\n"}
        return 0, answers.get(command[1], "")

    assert TmuxSessions(run=run).show_line_one() == []
    assert ["tmux", "set-option", "-t", "=devorg:", "@devorg_head", line] in sent
