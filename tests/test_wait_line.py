"""The moving line of a slow wait (CLI-R43, issue #5577).

A fake terminal and a fake clock drive the line by hand, so no test sleeps.
"""

from __future__ import annotations

import io
from typing import TYPE_CHECKING

from dev_org.entries.cli import cli_shell
from dev_org.foundation.support.wait_line import WaitLine

if TYPE_CHECKING:
    import pytest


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


def test_a_wait_over_a_second_on_a_terminal_draws_one_line_and_clears_it() -> None:
    stream = FakeTerminal()
    _wait(stream)
    written = stream.getvalue()
    assert "\n" not in written
    assert written.count("\r") >= 3
    frames = [part for part in written.split("\r") if part.strip()]
    assert frames == ["waiting for the board… 1s", "waiting for the board… 3s"]
    assert written.endswith("\r" + " " * len(frames[-1]) + "\r")


def test_a_wait_of_a_second_or_less_draws_nothing() -> None:
    stream = FakeTerminal()
    _wait(stream, steps=(0.4, 1.0))
    assert stream.getvalue() == ""


def test_a_pipe_gets_nothing_for_the_wait() -> None:
    stream = FakeTerminal(tty=False)
    _wait(stream)
    assert stream.getvalue() == ""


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
