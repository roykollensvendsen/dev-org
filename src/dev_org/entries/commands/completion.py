"""The ``completion`` command: print a generated bash or zsh completion script."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.entries.cli.cli_shell import Exit, result
from dev_org.entries.cli.completion import script as completion_script

if TYPE_CHECKING:
    import argparse


def completion(args: argparse.Namespace) -> int:
    """Print a shell completion script for bash or zsh (t-GH-202).

    ``dev-org completion bash`` prints a ``complete`` function to install with
    ``eval "$(dev-org completion bash)"`` in the shell's rc file. The script
    is generated from the same command-and-option table the parser reads, so
    the words it completes are always the options ``--help`` documents — the
    two cannot drift. It is a view over the command surface; nothing here
    touches the board or the work. Each line goes through the shell's result
    writer, so piping it into ``head`` ends it quietly (CLI-R5).
    """
    for line in completion_script(args.shell).rstrip("\n").splitlines():
        result(line)
    return Exit.OK
