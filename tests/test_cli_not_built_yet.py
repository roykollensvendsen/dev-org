"""A command the specification names but dev-org lacks answers the same way, every time (CLI-R32).

The command table in the help module marks each such command. Run, it prints
an error of at most three lines and exits 5; its line in ``dev-org --help``
and its own ``--help`` page both carry the mark ``(not built yet)``. Each test
reads the table, so a command marked later is checked without a new test.
"""

from __future__ import annotations

import re

import pytest

from dev_org.cli import COMMANDS, build_parser, main
from dev_org.entries.cli.cli_shell import Exit
from dev_org.entries.commands import help as _help

MARK = "(not built yet)"

NOT_BUILT = _help.not_built_commands()


def test_the_table_marks_a_command_as_not_built() -> None:
    """The table names at least one such command today, so the checks below run on something."""
    assert NOT_BUILT, "the command table marks no command as not built yet"


@pytest.mark.parametrize("name", NOT_BUILT)
def test_a_not_built_command_prints_a_short_error_and_exits_5(
    name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Run, the command prints nothing on stdout, at most three lines on stderr, and exits 5."""
    code = main([name])
    out, err = capsys.readouterr()
    assert code == int(Exit.NOT_BUILT) == 5
    assert out == ""
    lines = err.strip().splitlines()
    assert 1 <= len(lines) <= 3, err
    assert f'"{name}" is not built yet' in lines[0]


def _top_help() -> str:
    return build_parser().format_help()


@pytest.mark.parametrize("name", NOT_BUILT)
def test_the_top_help_marks_a_not_built_command(name: str) -> None:
    """``dev-org --help`` shows the mark on the same line as the command's name."""
    assert re.search(rf"^\s+{re.escape(name)}\s.*{re.escape(MARK)}$", _top_help(), flags=re.MULTILINE)


@pytest.mark.parametrize("flag", ["--help", "-h"])
@pytest.mark.parametrize("name", NOT_BUILT)
def test_a_not_built_commands_own_help_shows_the_mark(
    name: str, flag: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org <name> --help`` prints its page with the mark and exits 0, not the exit-5 error."""
    code = main([name, flag])
    out, err = capsys.readouterr()
    assert code == int(Exit.OK)
    assert err == ""
    assert MARK in out.splitlines()[0]
    assert f"usage: dev-org {name}" in out


def test_a_built_command_never_carries_the_mark() -> None:
    """Only a command the table marks shows the mark; a built command's help stays as it is."""
    top = _top_help()
    for name in set(COMMANDS) - set(NOT_BUILT):
        assert not re.search(rf"^\s+{re.escape(name)}\s.*{re.escape(MARK)}$", top, re.MULTILINE), name
