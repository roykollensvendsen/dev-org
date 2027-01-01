"""Shell completion is real and cannot drift from the options ``--help`` shows.

t-GH-202: the CLI must be shell-completable (bash and zsh), and completion and
help must agree. The completion module is the one source both the parser and
the generated scripts are read from, so this proves three things: every
subcommand is completeable, every option a command takes is completeable, and
the command table the scripts and the parser share has no stray or missing
entries.
"""

from __future__ import annotations

import pytest

from dev_org.cli import _HANDLER, COMMANDS, build_parser
from dev_org.entries.cli.cli_shell import CliError, Exit
from dev_org.entries.cli.command_options import COMMAND_OPTIONS
from dev_org.entries.cli.completion import (
    COMMAND_HELP,
    _option_strings,
    bash_script,
    zsh_script,
)


def test_bash_completion_names_every_subcommand() -> None:
    """Each command a user can type appears as a bash completion word."""
    script = bash_script()
    for name in COMMANDS:
        assert f"    {name})" in script, f"bash omits the `{name}` branch"


def test_zsh_completion_names_every_subcommand() -> None:
    """Each command a user can type appears as a zsh completion word."""
    script = zsh_script()
    for name in COMMANDS:
        assert f"    {name})" in script, f"zsh omits the `{name}` branch"


def test_bash_completion_lists_every_commands_options() -> None:
    """The flags ``--help`` documents for a command are completeable in bash."""
    script = bash_script()
    for name in COMMANDS:
        for flag in _option_strings(COMMAND_OPTIONS[name]):
            assert flag in script, f"bash omits {flag} for {name}"


def test_zsh_completion_lists_every_commands_options() -> None:
    """The flags ``--help`` documents for a command are completeable in zsh."""
    script = zsh_script()
    for name in COMMANDS:
        for flag in _option_strings(COMMAND_OPTIONS[name]):
            assert f"'{flag}'" in script, f"zsh omits {flag} for {name}"


def test_the_command_table_is_one_consistent_set() -> None:
    """Parser commands, help table, option table, and handlers all agree."""
    assert set(COMMANDS) == set(COMMAND_HELP) == set(COMMAND_OPTIONS) == set(_HANDLER)
    for name, options in COMMAND_OPTIONS.items():
        for option in options:
            assert option.help, f"{name} option {option.flags} has no help text"


def test_every_subcommand_parses_on_its_own() -> None:
    """Each command parses by itself, so ``dev-org <command>`` never needs a global flag."""
    parser = build_parser()
    for name in COMMANDS:
        parsed = parser.parse_args([name])
        assert parsed.command == name


def test_a_foreign_option_is_refused_for_a_command_that_does_not_take_it() -> None:
    """Options belong to commands; a global elsewhere is not accepted here.

    ``--issue`` is a deliver option; tmux must refuse it rather than silently
    accepting a flag nobody on that surface uses. The refusal is the shell's
    typed-wrongly answer (exit 2), raised as ``CliError``.
    """
    parser = build_parser()
    with pytest.raises(CliError) as refusal:
        parser.parse_args(["tmux", "--issue", "5"])
    assert refusal.value.exit == Exit.USAGE
