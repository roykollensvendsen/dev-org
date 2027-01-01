"""CLI-R32: a command the specification names and the product lacks exits 5, and help marks it.

The command table of the help page marks each such command. These tests walk
every marked command through the real entry point, so a half-built command
that exits 0 or prints a traceback is caught, and check that the top-level
help marks exactly those commands and no built one.
"""

from __future__ import annotations

import re

import pytest

from dev_org import cli
from dev_org.entries.commands import help as _help

NOT_BUILT = _help.not_built_commands()
MARK = "(not built yet)"


def _top_help() -> str:
    """``dev-org --help`` with its wrapping undone, so a mark split over two lines still reads whole."""
    return re.sub(r"\s+", " ", cli.build_parser().format_help())


def test_the_command_table_names_a_command_not_built_yet() -> None:
    """The walk below is not empty: the table marks at least one command."""
    assert NOT_BUILT, "the help page marks no command as not built"


@pytest.mark.parametrize("name", NOT_BUILT)
def test_a_command_not_built_yet_exits_5_with_a_short_error(
    name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each marked command exits 5 with an error of at most three lines, and no traceback."""
    code = cli.main([name])
    captured = capsys.readouterr()
    lines = captured.err.strip().splitlines()
    assert code == 5, f"{name} exited {code}, not 5"
    assert 1 <= len(lines) <= 3, f"{name} printed {len(lines)} error lines: {captured.err!r}"
    assert lines[0] == f'error: "{name}" is not built yet'
    assert "Traceback" not in captured.err + captured.out


def test_help_marks_each_command_not_built_yet() -> None:
    """``dev-org --help`` shows each marked command with ``(not built yet)``."""
    text = _top_help()
    for name in NOT_BUILT:
        assert re.search(rf"\b{re.escape(name)}\b[^()]*\(not built yet\)", text), f"help does not mark {name}"


def test_help_marks_no_command_that_is_built() -> None:
    """A built command carries no mark: help holds exactly one mark per command not built."""
    for name in cli.COMMANDS:
        assert not _help.not_built(name), f"{name} is built but its help entry says not built"
    assert _top_help().count(MARK) == len(NOT_BUILT), "help marks a command that is built"
