"""No command waits for typed input: the command is the confirmation (CLI-R4, issue #5921).

An agent or a script that runs a command which asks a question hangs until
its time runs out. This test runs every command in the command table (the
``dev-org.commands.v1`` table of CLI-R49) bare, with standard input closed
and a limit of ten seconds, and fails naming the command that reads standard
input or runs out of time.

Standard input is closed twice over: file descriptor 0 points at
``/dev/null``, so a child process reads an end at once, and ``sys.stdin`` is
replaced by a stream that stops the run on its first read. A password
question goes to the terminal rather than standard input, so ``getpass`` is
stopped the same way.

Each run is in the clean room of ``tests/clean_room.py``: temporary folders
only, a log store nobody listens on, and no tool but ``git`` and an offline
``gh``, so no real engine can start (GEN-R52).
"""

from __future__ import annotations

import getpass
import io
import os
import signal
import sys
from typing import TYPE_CHECKING

import pytest
from tests import clean_room as room

from dev_org import cli

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from types import FrameType

#: How long one command may run before the test calls it waiting (issue #5921).
SECONDS = 10


class _ReadInput(BaseException):
    """A command read standard input; a BaseException, so no handler takes it."""


class _TooLong(BaseException):
    """The command ran past its time; a BaseException, so no handler takes it."""


class _ClosedInput(io.TextIOBase):
    """A standard input that stops the run on any read."""

    def readable(self) -> bool:
        """Say it can be read, so a command that tries is caught at the read."""
        return True

    def isatty(self) -> bool:
        """Not a terminal, as under an agent or a script."""
        return False

    def read(self, _size: int | None = -1) -> str:
        """Stop the run: the command asked for typed input."""
        raise _ReadInput

    def readline(self, _size: int | None = -1) -> str:  # type: ignore[override]
        """Stop the run: the command asked for a typed line."""
        raise _ReadInput


def _asked(*_args: object, **_kwargs: object) -> str:
    """Stand in for ``getpass.getpass``: a password question is typed input too."""
    raise _ReadInput


@pytest.fixture
def clean_room(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """An environment that holds only temporary folders and an unreachable log."""
    room.enter(monkeypatch, tmp_path)


@pytest.fixture
def closed_stdin(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Standard input closed for this process and every child it starts."""
    monkeypatch.setattr(sys, "stdin", _ClosedInput())
    monkeypatch.setattr(getpass, "getpass", _asked)
    saved = os.dup(0)
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    try:
        yield
    finally:
        os.dup2(saved, 0)
        os.close(saved)


def _stop(_signum: int, _frame: FrameType | None) -> None:
    raise _TooLong


def waits(argv: list[str]) -> str | None:
    """How ``dev-org <argv>`` waited for input, in words, or ``None`` when it did not."""
    label = f"dev-org {' '.join(argv)}"
    previous = signal.signal(signal.SIGALRM, _stop)
    signal.alarm(SECONDS)
    try:
        cli.main(argv)
    except SystemExit:
        return None
    except _ReadInput:
        return f"{label}: read standard input; take the answer as an option instead"
    except _TooLong:
        return f"{label}: still running after {SECONDS} s with standard input closed"
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    return None


COMMANDS = room.commands()


@pytest.mark.usefixtures("clean_room", "closed_stdin")
@pytest.mark.parametrize("command", COMMANDS)
def test_no_command_reads_standard_input_or_runs_out_of_time(command: str) -> None:
    """Criteria 1 and 3: each command, bare in a clean room, ends without asking anything."""
    problem = waits([command, *room.AIMED_AT_THE_ROOM.get(command, [])])
    assert problem is None, problem


def _asks(_args: object) -> int:
    """A handler that asks a question, as a command must not."""
    return 0 if input("Really stop? [y/N] ") == "y" else 1


def _hangs(_args: object) -> int:
    """A handler that waits on something that never comes."""
    signal.pause()
    return 0


@pytest.mark.usefixtures("clean_room", "closed_stdin")
def test_a_command_that_asks_a_question_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """Criterion 1: a planted question is caught at its read, naming the command."""
    monkeypatch.setitem(vars(cli)["_HANDLER"], "stop", _asks)
    assert waits(["stop"]) == "dev-org stop: read standard input; take the answer as an option instead"


@pytest.mark.usefixtures("clean_room", "closed_stdin")
def test_a_password_question_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """Criterion 1: a question asked through the terminal is caught as well."""
    monkeypatch.setitem(vars(cli)["_HANDLER"], "stop", lambda _args: len(getpass.getpass()))
    assert waits(["stop"]) == "dev-org stop: read standard input; take the answer as an option instead"


@pytest.mark.usefixtures("clean_room", "closed_stdin")
def test_a_command_that_runs_out_of_time_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """Criterion 1: a command still running at the limit fails, naming the command."""
    monkeypatch.setitem(vars(cli)["_HANDLER"], "stop", _hangs)
    monkeypatch.setattr(sys.modules[__name__], "SECONDS", 1)
    assert waits(["stop"]) == "dev-org stop: still running after 1 s with standard input closed"


@pytest.mark.usefixtures("closed_stdin")
def test_a_child_process_reads_an_end_at_once() -> None:
    """Criterion 1: standard input is closed for the processes a command starts."""
    assert os.read(0, 1) == b""


def test_the_table_holds_every_command_the_parser_dispatches() -> None:
    """Criterion 1: the runs cover the whole table, so a new command is run as well."""
    assert set(COMMANDS) == set(cli.COMMANDS)
