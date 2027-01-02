"""The ``commands`` command: the command line describes itself (CLI-R29, issue #280).

An agent drives dev-org through its command line, so it should learn what it
can do without scraping ``--help``. ``dev-org commands --json`` prints one
``dev-org.commands.v1`` document: every command with its one-line purpose, its
positional words, its options (name, help text, whether required), and its
exit codes (the number and its meaning). The document is read from the very
parser ``--help`` prints, and the exit codes from the table its help blocks
are written from, so the two cannot drift apart. The parser reaches the handler through the namespace (the
composition root sets ``root_parser``), so this module never imports the CLI.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from dev_org.entries.cli import cli_shell
from dev_org.entries.commands.help import exit_codes

#: The name of the document ``dev-org commands --json`` prints.
FORMAT = "dev-org.commands.v1"


def _actions(parser: argparse.ArgumentParser) -> list[argparse.Action]:
    """A parser's arguments; argparse keeps them on a field it does not publish."""
    return list(vars(parser)["_actions"])


def _subcommands(parser: argparse.ArgumentParser) -> list[tuple[str, str, argparse.ArgumentParser]]:
    """Each command's name, the purpose ``--help`` lists for it, and its subparser."""
    for action in _actions(parser):
        if isinstance(action.choices, dict):
            purposes = {pseudo.dest: pseudo.help or "" for pseudo in vars(action)["_choices_actions"]}
            return [(name, purposes.get(name, ""), sub) for name, sub in action.choices.items()]
    return []


def _argument(action: argparse.Action) -> dict[str, Any]:
    """One positional word or option, as the document names it."""
    entry: dict[str, Any] = {
        "name": action.option_strings[0] if action.option_strings else action.dest,
        "help": action.help or "",
        "required": bool(action.required),
    }
    if action.option_strings:
        entry["flags"] = list(action.option_strings)
        entry["takes_value"] = action.nargs != 0
    if action.choices is not None:
        entry["choices"] = list(action.choices)
    return entry


def _exit_codes(name: str) -> list[dict[str, Any]]:
    """The exit codes the help of ``name`` lists, as the document names them."""
    return [{"code": code, "meaning": meaning} for code, meaning in exit_codes(name)]


def describe(parser: argparse.ArgumentParser) -> dict[str, Any]:
    """The whole command surface of ``parser`` as one ``dev-org.commands.v1`` document."""
    commands = []
    for name, purpose, sub in _subcommands(parser):
        shown = [a for a in _actions(sub) if a.help != argparse.SUPPRESS and a.dest != "help"]
        commands.append(
            {
                "name": name,
                "purpose": purpose,
                "arguments": [_argument(a) for a in shown if not a.option_strings],
                "options": [_argument(a) for a in shown if a.option_strings],
                "exit_codes": _exit_codes(name),
            }
        )
    return {"format": FORMAT, "program": parser.prog, "commands": commands}


#: The sorted words of ``dev-org --help --json``, with either help flag.
_HELP_JSON = (["--help", "--json"], ["--json", "-h"])


def asks_for_help_json(argv: list[str]) -> bool:
    """Whether ``argv`` is ``dev-org --help --json``, in either order (CLI-R49).

    Only the program's own help counts: ``--json`` after a command keeps that
    command's meaning, so a command word anywhere makes this false.
    """
    return sorted(argv) in _HELP_JSON


def print_document(parser: argparse.ArgumentParser) -> int:
    """Print the ``dev-org.commands.v1`` document of ``parser``, as ``commands --json`` does."""
    cli_shell.result(json.dumps(describe(parser), indent=2))
    return 0


def commands_cmd(args: argparse.Namespace) -> int:
    """List every command and its options; with --json, as one JSON document.

    dev-org commands prints each command with its one-line purpose.
    dev-org commands --json prints the dev-org.commands.v1 document an agent
    reads instead of scraping --help.
    """
    parser = getattr(args, "root_parser", None)
    if not isinstance(parser, argparse.ArgumentParser):
        raise cli_shell.usage("dev-org commands needs the dev-org parser", next_step="dev-org commands")
    if getattr(args, "json", False):
        return print_document(parser)
    document = describe(parser)
    width = max((len(c["name"]) for c in document["commands"]), default=0)
    for command in document["commands"]:
        cli_shell.result(f"{command['name'].ljust(width)}  {command['purpose']}")
    return 0
