"""The overview's first line picks its alarm from a small ordered list.

The first line names the most serious problem: the loop lost, the loop
paused, the log down, or the loop stopped, in that order. These tests pin the
text for each alarm, for no alarm, and for a log that is down at the same
time as a loop alarm, so the order can live in a list without the line
changing (issue #3059).
"""

from __future__ import annotations

import pathlib

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.entries.cli import cli_view
from dev_org.entries.cli.cli_view import Loop, Source, SourceState, alarm

LOG_DOWN = Source("log", SourceState.UNREACHABLE, reason="connection refused")


@pytest.mark.parametrize(
    ("state", "line"),
    [
        ("lost", "LOOP LOST: 2 need you"),
        ("paused", "LOOP PAUSED: 2 need you"),
        ("stopped", "loop stopped: 2 need you"),
        ("running", "2 need you"),
    ],
)
def test_each_loop_state_gives_its_own_line(state: str, line: str) -> None:
    """A loop alarm leads the count; a running loop leaves the count alone."""
    assert alarm(2, loop=Loop(state), sources=[Source("log")]) == line


def test_a_log_that_is_down_gives_its_alarm() -> None:
    """With the loop running, or no loop known, a down log leads the line."""
    assert alarm(1, loop=Loop("running"), sources=[LOG_DOWN]) == "LOG DOWN: 1 needs you"
    assert alarm(1, sources=[LOG_DOWN]) == "LOG DOWN: 1 needs you"


def test_no_alarm_shows_only_the_count() -> None:
    """No loop and no sources: the line is the count, unsure when incomplete."""
    assert alarm(0) == "0 need you"
    assert alarm(3, complete=False) == "at least 3 need you"


@pytest.mark.parametrize(
    ("state", "line"),
    [
        ("lost", "LOOP LOST: 2 need you"),
        ("paused", "LOOP PAUSED: 2 need you"),
        ("stopped", "LOG DOWN: 2 need you"),
    ],
)
def test_a_down_log_ranks_below_lost_and_paused_but_above_stopped(state: str, line: str) -> None:
    """Lost and paused outrank a down log; a down log outranks a stopped loop."""
    assert alarm(2, loop=Loop(state), sources=[LOG_DOWN]) == line


def test_no_function_in_the_overview_view_is_over_complexity_10() -> None:
    """Every function stays simple, measured as ``dev-org quality`` measures it."""
    path = pathlib.Path(cli_view.__file__)
    functions = PythonAdapter().read(path.parent, path).functions
    assert functions is not None

    assert "alarm" in {f.name for f in functions}
    too_complex = [(f.name, f.complexity) for f in functions if (f.complexity or 0) > 10]
    assert too_complex == []
