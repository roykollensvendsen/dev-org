"""No command ends in a traceback, whatever fault it meets (issue #5895, CLI-R42).

Single commands were mended one at a time (issue #5790, issue #5785). This
test runs every command in the command table (the ``dev-org.commands.v1``
table of CLI-R49) against the faults that caused those tracebacks: an
argument it does not accept, and a log store that refuses the connection.

Each run is a clean room (``tests/clean_room.py``): temporary folders only,
a log store nobody listens on, and no tool but ``git`` and an offline ``gh``.

Every run must end with one of the six exit codes of CLI-R6, no line of
stderr may start ``Traceback``, and the error must be at most three lines
(CLI-R7). A failure names the command, the fault and the traceback's first
and last lines, so the mend can be found without running the test again.
"""

from __future__ import annotations

import signal
import sys
import traceback
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from tests import clean_room as room

from dev_org import cli
from dev_org.entries.cli import cli_shell
from dev_org.entries.cli.cli_shell import Exit

if TYPE_CHECKING:
    from pathlib import Path
    from types import FrameType

#: An option no command accepts.
_UNKNOWN_OPTION = "--no-such-option-5895"

#: How long one command may run before the test calls it hung (CLI-R4).
_SECONDS = 60

_SIX = {int(code) for code in Exit}


@dataclass(frozen=True)
class Fault:
    """One command and the fault it is given: what is typed, and how to name it."""

    command: str
    given: str
    argv: list[str]

    @property
    def label(self) -> str:
        """The command and the fault, as a failure names them."""
        return f"dev-org {self.command}, given {self.given}"


@dataclass(frozen=True)
class Outcome:
    """What one command left behind: its exit code and its stderr."""

    code: int | None
    stderr: list[str]


class _TooLong(BaseException):
    """The command ran past its time; a BaseException, so no handler takes it."""


@pytest.fixture
def clean_room(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """An environment that holds only temporary folders and an unreachable log."""
    room.enter(monkeypatch, tmp_path)


def _stop(_signum: int, _frame: FrameType | None) -> None:
    raise _TooLong


def _traced(lines: list[str]) -> str:
    """The first and last lines of a printed traceback: where it starts, what it was."""
    return f"traceback: {lines[0]} ... {lines[-1]}"


def _run(fault: Fault, capsys: pytest.CaptureFixture[str]) -> Outcome:
    """Run ``dev-org <argv>`` in this process, as the shell would see it end.

    An error that leaves ``main`` is what the shell would print as a
    traceback, so it fails the test at once, naming the command and the fault.
    """
    previous = signal.signal(signal.SIGALRM, _stop)
    signal.alarm(_SECONDS)
    code: int | None = None
    try:
        code = cli.main(fault.argv)
    except SystemExit as leaving:
        code = leaving.code if isinstance(leaving.code, int) else 1
    except _TooLong:
        pytest.fail(f"{fault.label}: still running after {_SECONDS} s")
    except Exception as error:
        printed = "".join(traceback.format_exception(error)).splitlines()
        message = f"{fault.label}: {_traced(printed)}"
        raise AssertionError(message) from error
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    return Outcome(code, capsys.readouterr().err.splitlines())


def _error_block(stderr: list[str]) -> list[str]:
    """The error of CLI-R7: stderr from its first ``error:`` line on."""
    starts = [index for index, line in enumerate(stderr) if line.startswith("error:")]
    return stderr[starts[0] :] if starts else []


def _problems(outcome: Outcome) -> list[str]:
    """Each way the run broke CLI-R42, CLI-R6 or CLI-R7, in words."""
    found = []
    starts = [index for index, line in enumerate(outcome.stderr) if line.startswith("Traceback")]
    if starts:
        found.append(_traced(outcome.stderr[starts[0] :]))
    if outcome.code not in _SIX:
        found.append(f"exit code {outcome.code}, not one of {sorted(_SIX)}")
    error = _error_block(outcome.stderr)
    if len(error) > 3:
        found.append(f"an error of {len(error)} lines, more than three: {error[:4]}")
    return found


def _check(fault: Fault, capsys: pytest.CaptureFixture[str]) -> None:
    """Fail naming the command, the fault and the first line of what went wrong."""
    problems = _problems(_run(fault, capsys))
    assert not problems, f"{fault.label}: " + "; ".join(problems)


COMMANDS = room.commands()


@pytest.mark.usefixtures("clean_room")
@pytest.mark.parametrize("command", COMMANDS)
def test_an_argument_a_command_does_not_accept_ends_without_a_traceback(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criteria 1-3: an unknown option is refused in the shell's shape, never a stack."""
    _check(Fault(command, f"the unknown option {_UNKNOWN_OPTION}", [command, _UNKNOWN_OPTION]), capsys)


@pytest.mark.usefixtures("clean_room")
@pytest.mark.parametrize("command", COMMANDS)
def test_a_log_store_that_cannot_be_reached_ends_without_a_traceback(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criteria 1-3: with the log store refusing every connection, no command ends in a stack."""
    argv = [command, *room.AIMED_AT_THE_ROOM.get(command, [])]
    _check(Fault(command, "a log store that refuses the connection", argv), capsys)


def _crash(_args: object) -> int:
    """A handler that fails as an unmended command does."""
    message = "the log store said no"
    raise LookupError(message)


def _printed_stack(_args: object) -> int:
    """A handler that prints a stack and a long error itself, then returns a stray code."""
    sys.stderr.write("Traceback (most recent call last):\n")
    sys.stderr.write("error: one\n  why: two\n  next: three\n  and: four\n")
    return 7


@pytest.mark.usefixtures("clean_room")
def test_a_failure_names_the_command_the_fault_and_the_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 3: an escaped error is reported by command, fault and its first and last lines."""
    monkeypatch.setitem(vars(cli)["_HANDLER"], "status", _crash)
    with pytest.raises(AssertionError) as failed:
        _check(Fault("status", "a planted crash", ["status"]), capsys)
    assert str(failed.value) == (
        "dev-org status, given a planted crash: traceback: Traceback (most recent call last):"
        " ... LookupError: the log store said no"
    )


@pytest.mark.usefixtures("clean_room")
def test_a_printed_stack_a_stray_code_and_a_long_error_are_each_named(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: each of the three checks fails on its own, in words."""
    monkeypatch.setitem(vars(cli)["_HANDLER"], "status", _printed_stack)
    monkeypatch.setattr(cli_shell, "checked", int)
    with pytest.raises(AssertionError) as failed:
        _check(Fault("status", "a planted stack", ["status"]), capsys)
    words = str(failed.value)
    assert words.startswith("dev-org status, given a planted stack: traceback: Traceback")
    assert "exit code 7, not one of [0, 1, 2, 3, 4, 5]" in words
    assert "an error of 4 lines, more than three" in words


def test_the_table_holds_every_command_the_parser_dispatches() -> None:
    """Criterion 1: the runs cover the whole table, so a new command is run as well."""
    assert set(COMMANDS) == set(cli.COMMANDS)
    assert len(COMMANDS) == len(set(COMMANDS))
