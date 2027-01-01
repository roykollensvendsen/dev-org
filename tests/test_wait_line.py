"""The moving line of a slow wait (CLI-R43, issue #5577).

A fake terminal and a fake clock drive the line by hand, so no test sleeps.
"""

from __future__ import annotations

import contextlib
import io

import pytest

from dev_org.entries.cli import cli_shell
from dev_org.foundation.support.wait_line import WaitLine


class FakeTerminal(io.StringIO):
    """A stream that says it is a terminal, or not, and keeps what it got."""

    def __init__(self, *, tty: bool = True) -> None:
        """Remember whether this fake is a terminal."""
        super().__init__()
        self._tty = tty

    def isatty(self) -> bool:
        """Whether a person would see this stream."""
        return self._tty


class FakeClock:
    """A clock that moves only when the test says so."""

    def __init__(self) -> None:
        """Start at zero."""
        self.now = 0.0

    def __call__(self) -> float:
        """The current fake time."""
        return self.now


def _wait(stream: FakeTerminal, *, quiet: bool = False, steps: tuple[float, ...] = (0.5, 1.5, 3.2)) -> None:
    """Run one wait on ``stream`` whose clock passes ``steps``, ticking at each."""
    clock = FakeClock()
    with WaitLine("the board", stream=stream, quiet=quiet, clock=clock, threaded=False) as line:
        for moment in steps:
            clock.now = moment
            line.tick()


def test_a_shown_wait_ends_with_one_line_in_place_of_the_moving_line() -> None:
    stream = FakeTerminal()
    _wait(stream)
    moving, last = "waiting for the board… 1s", "waiting for the board… 3s"
    wiped = " " * len(last)
    assert stream.getvalue() == f"\r{moving}\r{last}\r{wiped}\rwaited for the board 3s\n"


def test_the_ending_line_counts_to_the_end_of_the_wait_not_to_the_last_redraw() -> None:
    stream, clock = FakeTerminal(), FakeClock()
    with WaitLine("GitHub", stream=stream, clock=clock, threaded=False) as line:
        clock.now = 2.0
        line.tick()
        clock.now = 7.4
    assert stream.getvalue().endswith("\rwaited for GitHub 7s\n")


@pytest.mark.parametrize(("columns", "width"), [("200", 80), ("80", 80), ("60", 40)])
def test_a_long_name_is_cut_so_every_line_fits_and_keeps_its_time(
    monkeypatch: pytest.MonkeyPatch, columns: str, width: int
) -> None:
    monkeypatch.setenv("COLUMNS", columns)
    stream, clock = FakeTerminal(), FakeClock()
    with WaitLine("the board of " + "x" * 200, stream=stream, clock=clock, threaded=False) as line:
        clock.now = 754.0
        line.tick()
    moving, _wiped, ending = stream.getvalue().split("\r")[1:]
    assert len(moving) == len(ending.rstrip("\n")) == width
    assert moving.startswith("waiting for the board of x")
    assert moving.endswith("x…… 754s")
    assert ending.startswith("waited for the board of x")
    assert ending.endswith("x… 754s\n")


def test_a_wait_that_fails_still_says_how_long_it_took() -> None:
    assert _stopped_by(OSError()).endswith("\rwaited for GitHub 2s\n")


def test_a_wait_stopped_with_ctrl_c_is_wiped_and_adds_no_line() -> None:
    written = _stopped_by(KeyboardInterrupt())
    assert "waited for" not in written
    assert written.endswith(" \r")


def _stopped_by(error: BaseException) -> str:
    """What the terminal got from a shown wait that ``error`` stopped."""
    stream, clock = FakeTerminal(), FakeClock()
    with (
        contextlib.suppress(type(error)),
        WaitLine("GitHub", stream=stream, clock=clock, threaded=False) as line,
    ):
        clock.now = 2.0
        line.tick()
        raise error
    return stream.getvalue()


def test_a_short_wait_and_a_pipe_or_file_get_nothing_at_all() -> None:
    terminal, pipe = FakeTerminal(), FakeTerminal(tty=False)
    _wait(terminal, steps=(0.4, 1.0))
    _wait(pipe)
    assert terminal.getvalue() == ""
    assert pipe.getvalue() == ""


def test_json_output_on_a_terminal_gets_nothing_for_the_wait() -> None:
    stream = FakeTerminal()
    _wait(stream, quiet=True)
    assert stream.getvalue() == ""


def test_the_shell_waiting_line_with_json_leaves_both_streams_as_they_were(
    capsys: pytest.CaptureFixture[str],
) -> None:
    stderr = FakeTerminal()
    with cli_shell.waiting("the board", json_output=True, stream=stderr) as line:
        line.tick()
        cli_shell.result("one result")
    assert capsys.readouterr().out == "one result\n"
    assert stderr.getvalue() == ""
