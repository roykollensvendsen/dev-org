"""A view's drawn mark holds the real time, never the fixture's (TMUX-R8, issue #6150).

Each view writes ``@devorg_drawn`` on its window whenever it draws: the real
time in whole seconds since 1970. A watcher tells a live view from a dead one
by that mark, so a view that wrote its test clock's time, or a time with a
fraction, would look dead or alive when it is not. These tests draw a view
with a fixture clock set far in the past, on a tmux server the test started
itself and names with ``-S`` (TMUX-R27), and read the mark back from tmux.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from dev_org.core.observe.views.views import overview, windows
from dev_org.core.run.sessions.tmux import TmuxSessions
from dev_org.core.run.sessions.tmux.names import window_target

if TYPE_CHECKING:
    from pathlib import Path

#: The fixture clock: far in the past, so a mark taken from it is unmistakable.
FIXTURE_READ_AT = datetime(1990, 1, 1, 12, 0, tzinfo=UTC)

#: How far the mark may lie from the real clock read around the drawing.
SLACK_S = 2

#: One tmux call on the private server: the command in, its code and output back.
Runner = Callable[[list[str]], tuple[int, str]]


@pytest.fixture
def private_tmux(tmp_path: Path) -> Iterator[Runner]:
    """A tmux server this test started itself; every call names its socket with ``-S``."""
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    socket_dir = tmp_path / "tmux"
    socket_dir.mkdir()
    socket = str(socket_dir / "drawn.sock")
    env = {**os.environ, "TMUX_TMPDIR": str(socket_dir)}
    env.pop("TMUX", None)
    env.pop("TMUX_PANE", None)

    def run(command: list[str]) -> tuple[int, str]:
        done = subprocess.run(
            ["tmux", "-S", socket, *command[1:]], capture_output=True, text=True, env=env, check=False
        )
        return done.returncode, done.stdout + done.stderr

    code, out = run(["tmux", "new-session", "-d", "-s", "probe", "-n", "x"])
    if code != 0:
        pytest.skip(f"cannot start a private tmux server: {out.strip()}")
    yield run
    run(["tmux", "kill-server"])


def _window(run: Runner) -> tuple[TmuxSessions, str]:
    """The service bound to the private server, and the id of one delivery window."""
    service = TmuxSessions(run=run)
    service.ensure_devorg_frame()
    window_id, diagnostics = service.ensure_issue_window(13)
    assert diagnostics == []
    assert window_id is not None
    return service, window_id


def _draw_once(service: TmuxSessions, target: str) -> str:
    """Draw the view once with the fixture clock, writing its window's options as it draws."""
    lines = overview.render_overview(["0 need you"], height=4, read_at=FIXTURE_READ_AT, width=80)
    windows.in_place_frame(lines)
    assert service.write_window_drawn(target, "running", "●") == []
    return _drawn(service, target)


def _drawn(service: TmuxSessions, target: str) -> str:
    """The ``@devorg_drawn`` tmux holds on the window, read back from the server."""
    code, out = service.run(
        ["tmux", "show-options", "-v", "-w", "-q", "-t", window_target(target), "@devorg_drawn"]
    )
    assert code == 0, out
    return out.strip()


def test_a_draw_with_an_old_fixture_clock_writes_the_real_time(private_tmux: Runner) -> None:
    """TMUX-R8: the mark is whole seconds within two seconds of now, never 1990."""
    service, target = _window(private_tmux)
    before = time.time()
    drawn = _draw_once(service, target)
    after = time.time()

    assert drawn.isdigit(), f"not whole seconds since 1970: {drawn!r}"
    assert before - SLACK_S <= int(drawn) <= after + SLACK_S
    assert int(drawn) != int(FIXTURE_READ_AT.timestamp())


def test_a_second_draw_writes_the_mark_again_never_smaller(private_tmux: Runner) -> None:
    """TMUX-R8: every drawing writes the mark anew, and it never runs backwards."""
    service, target = _window(private_tmux)
    first = _draw_once(service, target)
    service.run(["tmux", "set-option", "-w", "-t", window_target(target), "@devorg_drawn", "0"])

    second = _draw_once(service, target)

    assert second != "0", "the second draw did not write the mark again"
    assert int(second) >= int(first)
