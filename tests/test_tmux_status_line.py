"""The ``devorg`` session's status line shows line 1 of ``dev-org status`` (issue #5614).

Each test starts its own tmux server in a throwaway folder and names its
socket in every call, so none can reach the operator's server (TMUX-R27). The
loop's real tick runs against that server.
"""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import subprocess
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest

from dev_org import board_wiring, loop_events
from dev_org.commands import status as status_module
from dev_org.commands import work
from dev_org.commands.status.render import overview_lines
from dev_org.core import loop_handover
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.limits import parse_limits
from dev_org.core.tmux import DEVORG, OWNED_MARK, TmuxSessions
from dev_org.loop_wiring import tmux as loop_tmux

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Iterator

#: The loop's tick, by the name the loop wires it under.
_TICK = "_tmux_tick"

#: How long a drawn line may take to appear before the test gives up.
_DRAWN_WITHIN_S = 10.0


class _Server:
    """One private tmux server, and every command dev-org sent it."""

    def __init__(self, folder: pathlib.Path, env: dict[str, str]) -> None:
        """Bind to the socket ``test.sock`` in ``folder``; nothing is started yet.

        The socket is named from inside its folder: a full path under a deep
        work folder is longer than a socket's name may be.
        """
        self.folder = folder
        self.env = env
        self.sent: list[list[str]] = []
        self.refused = ""

    def tmux(self, *words: str) -> tuple[int, str]:
        """Run one tmux command on this server only."""
        done = subprocess.run(
            ["tmux", "-S", "./test.sock", *words],
            cwd=self.folder,
            capture_output=True,
            text=True,
            env=self.env,
            check=False,
        )
        return done.returncode, done.stdout + done.stderr

    def run(self, command: list[str]) -> tuple[int, str]:
        """Answer dev-org's own command, sent here in place of ``-L devorg-tmux``."""
        words = command[3:] if command[1:2] == ["-L"] else command[1:]
        self.sent.append(words)
        if self.refused and words[0] == "set-option" and self.refused in words:
            return 1, "tmux said no"
        return self.tmux(*words)

    def options(self, *where: str) -> str:
        """Every option set at ``where``, as tmux lists them."""
        code, out = self.tmux("show-options", *where)
        assert code == 0, out
        return out

    def drawn(self, session: str, words: str) -> str:
        """The bottom line a client attached to ``session`` sees, once it shows ``words``.

        The client runs in a pane of a second session, so what is read is the
        line tmux really drew. The last line is returned when time runs out.
        """
        attach = f"cd {shlex.quote(str(self.folder))} && env -u TMUX tmux -S ./test.sock attach -t ={session}"
        viewer = f"viewer-{session}"
        self.tmux("new-session", "-d", "-s", viewer, "-x", "100", "-y", "12", attach)
        self.tmux("set-option", "-t", viewer, "status", "off")
        end = time.monotonic() + _DRAWN_WITHIN_S
        line = ""
        while time.monotonic() < end:
            rows = self.tmux("capture-pane", "-p", "-t", f"={viewer}:")[1].rstrip("\n").splitlines()
            line = rows[-1] if rows else ""
            if words in line:
                break
            time.sleep(0.05)
        return line


@pytest.fixture
def server(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Server]:
    """A private server holding dev-org's ``devorg`` session and the operator's ``mine``."""
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    env = {key: value for key, value in os.environ.items() if key not in {"TMUX", "TMUX_PANE"}}
    env.update(TMUX_TMPDIR=str(tmp_path), TERM="xterm", LC_ALL="C.UTF-8")
    private = _Server(tmp_path, env)
    code, out = private.tmux("-f", "/dev/null", "new-session", "-d", "-s", "mine", "-n", "x")
    assert code == 0, f"cannot start a private tmux server: {out}"
    private.tmux("new-session", "-d", "-s", DEVORG, "-n", "status")
    private.tmux("set-option", "-t", f"={DEVORG}:", "@devorg", OWNED_MARK)

    def build(**kwargs: object) -> TmuxSessions:
        kwargs["window_commands"] = {}  # plain shells: no dev-org program starts in a pane
        return TmuxSessions(run=private.run, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(loop_tmux, "TmuxSessions", build)
    monkeypatch.setattr(loop_tmux, "_tmux_server_up", lambda: True)
    monkeypatch.setattr(loop_tmux, "_tmux_tick_issues", list)
    yield private
    private.tmux("kill-server")


def _tick(words: str) -> None:
    """Run the loop's real tick once while line 1 of ``dev-org status`` is ``words``."""
    tick: Callable[[Callable[[], str]], None] = getattr(loop_tmux, _TICK)
    tick(lambda: words)


def _head_writes(server: _Server) -> list[list[str]]:
    """The commands that wrote what the status line shows, and forget them."""
    names = {"@devorg_head", "status", "status-left", "status-left-length"}
    writes = [words for words in server.sent if words[0] == "set-option" and names & set(words)]
    server.sent.clear()
    return writes


@pytest.mark.parametrize(
    "words",
    ["2 need you", "LOOP PAUSED: at least 13 need you", "50% of #13 #[fg=red] #{session_name}"],
)
def test_the_drawn_status_line_opens_with_line_one(server: _Server, words: str) -> None:
    """A client attached to ``devorg`` sees line 1 whole and word for word, then the windows."""
    _tick(words)
    line = server.drawn(DEVORG, words)
    assert line.startswith(f"{words} ")
    assert "status" in line.removeprefix(words)


def test_the_work_command_s_loop_shows_what_dev_org_status_opens_with(
    server: _Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One look of the loop ``dev-org work --loop`` builds draws line 1 of ``dev-org status``."""
    asks = BoardIssue(external_id="9", title="issue 9", labels=frozenset({"needs:human"}))
    monkeypatch.setattr(status_module, "_now", lambda: datetime.now(UTC).astimezone())
    monkeypatch.setattr(status_module, "_board", lambda _repo: [asks])
    monkeypatch.setattr(status_module, "_store", lambda: None)
    monkeypatch.setattr(board_wiring, "kept_open_issues", lambda: [asks])
    monkeypatch.setattr(board_wiring, "ensure_loop_labels", lambda _repo: None)
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda _repo: [asks])
    monkeypatch.setattr(loop_events, "loop_event_sink", lambda: lambda _kind, _payload: None)
    monkeypatch.setattr(loop_handover, "claim", lambda: None)
    monkeypatch.setattr(work, "_ready_limits", lambda: parse_limits(""))
    monkeypatch.setattr(work, "_groom_board", lambda _repo: None)

    def loop_from_the_command(**kwargs: Any) -> BoardLoop:
        # The command's own tick; the rest of the rig stays out.
        return BoardLoop(fetch=kwargs["fetch"], deliver=lambda _i: None, tmux_tick=kwargs["tmux_tick"])

    def one_look(_args: argparse.Namespace, loop: BoardLoop) -> int:
        return loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)

    monkeypatch.setattr(work, "BoardLoop", loop_from_the_command)
    monkeypatch.setattr(work, "_run_loop", one_look)

    work.work(
        argparse.Namespace(
            dry_run=False, repo="owner/repo", loop=True, interval=0, max_concurrent=None, max_cycles=1
        )
    )

    expected = overview_lines(status_module.read_overview([]))[0]
    assert expected == "LOG DOWN: at least 1 needs you"
    assert server.drawn(DEVORG, expected).startswith(f"{expected} ")


def test_new_words_are_shown_and_unchanged_ones_not_written_again(server: _Server) -> None:
    """The pass after a change writes the head alone; a pass without a change writes nothing."""
    _tick("2 need you")
    assert _head_writes(server)

    _tick("2 need you")
    assert _head_writes(server) == []

    _tick("1 needs you")
    assert [words[-2:] for words in _head_writes(server)] == [["@devorg_head", "1 needs you"]]
    assert server.drawn(DEVORG, "1 needs you").startswith("1 needs you ")


def test_only_the_devorg_session_s_options_are_set(
    server: _Server, capsys: pytest.CaptureFixture[str]
) -> None:
    """The operator's session, its drawn line and the global options stay as they were.

    That holds when tmux refuses too: the refusal is printed and the tick returns.
    """
    places = (("-t", "=mine:"), ("-g",), ("-g", "-w"), ("-s",))
    before = [server.options(*place) for place in places]

    server.refused = "@devorg_head"
    _tick("2 need you")
    assert "cannot set @devorg_head: tmux said no" in capsys.readouterr().err
    assert [server.options(*place) for place in places] == before

    server.refused = ""
    _tick("2 need you")
    assert [server.options(*place) for place in places] == before
    assert "2 need you" not in server.drawn("mine", "[mine]")
    assert "2 need you" in server.options("-t", f"={DEVORG}:")


def test_a_refusal_is_reported_and_the_tick_goes_on(
    server: _Server, capsys: pytest.CaptureFixture[str]
) -> None:
    """An option tmux refuses is reported: the reason is printed, and the tick writes the rest."""
    server.refused = "@devorg_head"

    _tick("2 need you")

    assert "devorg: cannot set @devorg_head: tmux said no" in capsys.readouterr().err
    assert "status-left-length 1000" in server.options("-t", f"={DEVORG}:")


def test_a_session_whose_name_only_starts_alike_is_never_written(server: _Server) -> None:
    """With ``devorg`` gone, ``devorg-t-GH-13`` is not taken for it: tmux refuses instead."""
    server.tmux("rename-session", "-t", f"={DEVORG}", "devorg-t-GH-13")
    before = server.options("-t", "=devorg-t-GH-13:")

    diagnostics = TmuxSessions(run=server.run).install_status_line("2 need you")

    assert diagnostics
    assert server.options("-t", "=devorg-t-GH-13:") == before
