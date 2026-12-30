"""Every command's error is at most three lines, and none of it on stdout (issue #6086, CLI-R7).

Issue #5895 proved that no command ends in a traceback, and issue #6004 that
each exit code is one of the six. This test proves the length of what a
refused or failed command prints: each command of the command table (the
``dev-org.commands.v1`` table of CLI-R49) is run in a clean room
(``tests/clean_room.py``) so that it refuses or fails, and the whole of
stderr must then hold at most three lines, with no error text on stdout.

Two faults reach every command: an option no command accepts, which is
refused, and a log store that refuses the connection, which a command that
needs the log fails on. A command that still succeeds without the log has
nothing to prove for that fault.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from tests import clean_room as room

from dev_org import cli

if TYPE_CHECKING:
    from pathlib import Path

#: The most lines an error may hold (CLI-R7).
MAX_LINES = 3

#: An option no command accepts.
UNKNOWN_OPTION = "--no-such-option-6086"

#: The words that start an error line, wherever it is printed.
ERROR_STARTS = ("error:", "Traceback")


@dataclass(frozen=True)
class Printed:
    """What one run of a command left behind: its exit code, stdout and stderr."""

    code: int
    out: list[str]
    err: list[str]


@pytest.fixture
def clean_room(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """An environment of temporary folders only, with a log store nobody serves."""
    room.enter(monkeypatch, tmp_path)


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> Printed:
    """Run ``dev-org <argv>`` in this process, as the shell would see it end."""
    capsys.readouterr()
    try:
        code = cli.main(argv)
    except SystemExit as leaving:
        code = leaving.code if isinstance(leaving.code, int) else 1
    captured = capsys.readouterr()
    return Printed(code, captured.out.splitlines(), captured.err.splitlines())


def _error_lines_on_stdout(out: list[str]) -> list[str]:
    """The lines of stdout that are error text, which belongs on stderr (CLI-R5)."""
    return [line for line in out if line.lstrip().startswith(ERROR_STARTS)]


def _problems(printed: Printed) -> list[str]:
    """Each way a refused or failed run broke CLI-R7 or CLI-R5, in words."""
    found = []
    if len(printed.err) > MAX_LINES:
        found.append(f"{len(printed.err)} lines on stderr, more than {MAX_LINES}: {printed.err}")
    on_stdout = _error_lines_on_stdout(printed.out)
    if on_stdout:
        found.append(f"error text on stdout: {on_stdout}")
    return found


def _check(argv: list[str], printed: Printed) -> None:
    """Fail naming the command as typed and how its error broke the rule."""
    problems = _problems(printed)
    assert not problems, f"dev-org {' '.join(argv)}: " + "; ".join(problems)


COMMANDS = room.commands()


@pytest.mark.usefixtures("clean_room")
@pytest.mark.parametrize("command", COMMANDS)
def test_a_refused_option_prints_an_error_of_at_most_three_lines(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: an option the command does not accept is refused in three lines at most."""
    argv = [command, UNKNOWN_OPTION]
    printed = _run(argv, capsys)
    assert printed.code != 0, f"dev-org {' '.join(argv)} was not refused"
    _check(argv, printed)


@pytest.mark.usefixtures("clean_room")
@pytest.mark.parametrize("command", COMMANDS)
def test_a_refused_option_keeps_its_next_step_within_the_three_lines(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 3: holding the error to three lines never drops the step the reader takes next."""
    printed = _run([command, UNKNOWN_OPTION], capsys)
    assert printed.err[0].startswith("error:"), printed.err
    assert any(line.lstrip().startswith("next:") for line in printed.err), printed.err


@pytest.mark.usefixtures("clean_room")
@pytest.mark.parametrize("command", COMMANDS)
def test_a_command_that_fails_without_its_log_prints_at_most_three_lines(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: with the log store unreachable, a command that fails says so in three lines."""
    argv = [command, *room.AIMED_AT_THE_ROOM.get(command, [])]
    printed = _run(argv, capsys)
    if printed.code == 0:
        return
    _check(argv, printed)


def _four_lines(_args: object) -> int:
    """A handler that prints one line too many, and an error on stdout."""
    sys.stderr.write("error: one\n  why:  two\n  next: three\n  and: four\n")
    sys.stdout.write("error: printed where results go\n")
    return 1


@pytest.mark.usefixtures("clean_room")
def test_a_fourth_line_fails_naming_the_command_and_the_line_count(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: an error grown to four lines fails, naming the command and the count."""
    monkeypatch.setitem(vars(cli)["_HANDLER"], "status", _four_lines)
    argv = ["status"]
    with pytest.raises(AssertionError) as failed:
        _check(argv, _run(argv, capsys))
    words = str(failed.value)
    assert words.startswith("dev-org status: 4 lines on stderr, more than 3")
    assert "error text on stdout: ['error: printed where results go']" in words


def test_the_runs_cover_every_command_the_parser_dispatches() -> None:
    """Criterion 1: the runs cover the whole table, so a new command is run as well."""
    assert set(COMMANDS) == set(cli.COMMANDS)
