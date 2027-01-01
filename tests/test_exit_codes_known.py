"""Every command ends with one of the six exit codes, good input or bad (issue #6004, CLI-R6).

CLI-R6 closes the set: 0 done, 1 refused or failed, 2 typed wrongly, 3 cannot
reach, 4 not allowed, 5 not built yet. Every help text lists them, and this
test proves no command answers with another number.

The allowed codes are read from the table the help text prints
(``dev_org.entries.commands.help.exit_codes``, the line ``shared_exit_codes_help``
writes), never from a copy kept here. The commands are the ones in the table
behind ``dev-org --help --json`` (CLI-R49), each run twice in a clean room
(``tests/clean_room.py``): once as the parser accepts it, once with an option
it does not accept.
"""

from __future__ import annotations

import signal
from typing import TYPE_CHECKING

import pytest
from tests import clean_room as room

from dev_org import cli
from dev_org.entries.commands import help as command_help
from dev_org.entries.commands.commands import describe
from dev_org.service.loop.cli_errors import Exit

if TYPE_CHECKING:
    from pathlib import Path
    from types import FrameType

#: An option no command accepts.
_UNKNOWN_OPTION = "--no-such-option-6004"

#: How long one command may run before the test calls it hung (CLI-R4).
_SECONDS = 60

COMMANDS = room.commands()


class _TooLong(BaseException):
    """The command ran past its time; a BaseException, so no handler takes it."""


def allowed_codes() -> set[int]:
    """The exit codes every help text names, from the very table it prints them from."""
    return {code for code, _meaning in command_help.exit_codes("")}


@pytest.fixture
def clean_room(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """An environment that holds only temporary folders and an unreachable log."""
    room.enter(monkeypatch, tmp_path)


def _stop(_signum: int, _frame: FrameType | None) -> None:
    raise _TooLong


def _exit_code(argv: list[str]) -> int | None:
    """The code ``dev-org <argv>`` ends with, run in this process as the shell sees it."""
    previous = signal.signal(signal.SIGALRM, _stop)
    signal.alarm(_SECONDS)
    try:
        return cli.main(argv)
    except SystemExit as leaving:
        return leaving.code if isinstance(leaving.code, int) else 1
    except _TooLong:
        pytest.fail(f"dev-org {' '.join(argv)}: still running after {_SECONDS} s")
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def _check(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    """Fail naming the command line and the code when the code is not an allowed one."""
    code = _exit_code(argv)
    capsys.readouterr()
    allowed = sorted(allowed_codes())
    assert code in allowed, f"dev-org {' '.join(argv)}: exit code {code}, not one of {allowed}"


@pytest.mark.usefixtures("clean_room")
@pytest.mark.parametrize("command", COMMANDS)
def test_a_command_given_good_input_ends_with_a_known_exit_code(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: a command typed as its parser accepts it answers 0 to 5."""
    _check([command, *room.AIMED_AT_THE_ROOM.get(command, [])], capsys)


@pytest.mark.usefixtures("clean_room")
@pytest.mark.parametrize("command", COMMANDS)
def test_a_command_given_bad_input_ends_with_a_known_exit_code(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: a command given an option it does not accept answers 0 to 5."""
    _check([command, _UNKNOWN_OPTION], capsys)


def test_the_runs_cover_every_command_the_parser_dispatches() -> None:
    """Criterion 1: the runs read the command table, so a new command is run as well."""
    assert set(COMMANDS) == set(cli.COMMANDS)


def test_the_allowed_codes_are_the_six_the_help_text_prints() -> None:
    """Criterion 2: the codes come from the table behind every help's exit code line."""
    printed = command_help.shared_exit_codes_help()
    codes = allowed_codes()
    assert codes == {int(code) for code in Exit}
    assert all(f"{code} " in printed for code in codes)


def test_every_command_table_entry_names_only_allowed_codes() -> None:
    """Criterion 2: no command's help, as the command table holds it, names a seventh code."""
    allowed = allowed_codes()
    stray = {
        entry["name"]: codes
        for entry in describe(cli.build_parser())["commands"]
        if not (codes := {item["code"] for item in entry["exit_codes"]}) <= allowed
    }
    assert not stray, f"codes outside {sorted(allowed)}: {stray}"


def test_a_code_outside_the_six_fails_the_check(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: the check itself refuses a stray code, naming the command and the code."""
    monkeypatch.setattr(cli, "main", lambda _argv: 7)
    with pytest.raises(AssertionError) as failed:
        _check(["status"], capsys)
    assert "dev-org status: exit code 7, not one of [0, 1, 2, 3, 4, 5]" in str(failed.value)
