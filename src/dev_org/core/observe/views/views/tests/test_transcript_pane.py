"""A delivery window 120 columns wide shows the transcript at its right (TMUX-R20, issue #6589).

Each test starts its own tmux server and names its socket with ``-S`` in
every call (TMUX-R27). It lays out the window the way ``dev-org start`` and
the loop's tick do, through ``ensure_issue_window``, and reads the panes
back from tmux itself.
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
from dev_org.core.run.sessions.tmux.names import session_option_target, window_target

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

#: The issue whose delivery window is laid out.
ISSUE = 13

#: What the right pane runs: something that lives on, with the issue in it.
TRANSCRIPT = "sh -c 'echo transcript {issue}; sleep 600'"


@pytest.fixture
def private_run() -> Iterator[Callable[[list[str]], tuple[int, str]]]:
    """A runner bound to a throwaway tmux server, gone again when the test ends."""
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    folder = Path(tempfile.mkdtemp(prefix="tp-", dir=os.sep + "tmp"))
    env = {key: value for key, value in os.environ.items() if key not in {"TMUX", "TMUX_PANE"}}
    env["TMUX_TMPDIR"] = str(folder)
    socket = str(folder / "s")

    def run(command: list[str]) -> tuple[int, str]:
        """Run one tmux command on this test's own socket (TMUX-R27)."""
        full = ["tmux", "-S", socket, *command[1:]]
        done = subprocess.run(full, capture_output=True, text=True, env=env, check=False)
        return done.returncode, done.stdout + done.stderr

    yield run
    run(["tmux", "kill-server"])
    shutil.rmtree(folder, ignore_errors=True)


def _lay_out(run: Callable[[list[str]], tuple[int, str]], width: int) -> tuple[TmuxSessions, str]:
    """Lay the frame and the issue's window on a server whose windows are ``width`` wide."""
    service = TmuxSessions(run=run, window_commands={"transcript": TRANSCRIPT})
    assert service.ensure_devorg_frame() == []
    code, out = run(["tmux", "set-option", "-t", session_option_target(), "default-size", f"{width}x20"])
    assert code == 0, out
    window_id, diagnostics = service.ensure_issue_window(ISSUE)
    assert diagnostics == []
    assert window_id is not None
    return service, window_id


def _panes(run: Callable[[list[str]], tuple[int, str]], window_id: str) -> list[tuple[int, int, str]]:
    """Each pane of the window as ``(left column, width, start command)``."""
    fields = "#{pane_left}|#{pane_width}|#{pane_start_command}"
    code, out = run(["tmux", "list-panes", "-t", window_target(window_id), "-F", fields])
    assert code == 0, out
    panes = []
    for line in out.splitlines():
        left, width, command = line.split("|", 2)
        panes.append((int(left), int(width), command))
    return panes


def test_a_window_120_columns_wide_gets_the_transcript_at_its_right(
    private_run: Callable[[list[str]], tuple[int, str]],
) -> None:
    """Criterion 1: at 120 columns a second pane at the right shows the issue's transcript."""
    _service, window_id = _lay_out(private_run, 120)
    panes = _panes(private_run, window_id)
    assert len(panes) == 2, panes
    left, right = sorted(panes)
    assert left[:2] == (0, 80)
    assert right[:2] == (81, 39)
    assert f"transcript {ISSUE}" in right[2]


def test_a_window_119_columns_wide_gets_no_transcript_pane(
    private_run: Callable[[list[str]], tuple[int, str]],
) -> None:
    """Criterion 1: at 119 columns the window keeps its one pane."""
    _service, window_id = _lay_out(private_run, 119)
    assert len(_panes(private_run, window_id)) == 1


def test_laying_out_the_window_again_adds_no_third_pane(
    private_run: Callable[[list[str]], tuple[int, str]],
) -> None:
    """Criterion 2: the loop's next passes find the transcript pane and add none."""
    service, window_id = _lay_out(private_run, 120)
    for _ in range(2):
        again, diagnostics = service.ensure_issue_window(ISSUE)
        assert (again, diagnostics) == (window_id, [])
    assert len(_panes(private_run, window_id)) == 2


def test_a_window_grown_narrow_loses_its_transcript_pane(
    private_run: Callable[[list[str]], tuple[int, str]],
) -> None:
    """TMUX-R20: below 120 columns the next pass closes the transcript pane."""
    service, window_id = _lay_out(private_run, 120)
    code, out = private_run(["tmux", "resize-window", "-t", window_target(window_id), "-x", "100"])
    assert code == 0, out
    assert service.ensure_issue_window(ISSUE) == (window_id, [])
    assert len(_panes(private_run, window_id)) == 1
