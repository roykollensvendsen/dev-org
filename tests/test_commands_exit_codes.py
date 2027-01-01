"""The command list for programs names each command's exit codes (issue #5649, CLI-R49).

An agent reads ``dev-org commands --json`` instead of the help made for people.
These tests hold the exit codes in that document against the help page a person
sees, and hold the fields the document already had to their names and values.
"""

from __future__ import annotations

import argparse
import json
import re
from typing import Any

import pytest

from dev_org import cli
from dev_org.entries.commands.commands import describe


def _listed_commands(capsys: pytest.CaptureFixture[str]) -> dict[str, dict[str, Any]]:
    """Each command of the printed document, by its name."""
    assert cli.main(["commands", "--json"]) == 0
    return {entry["name"]: entry for entry in json.loads(capsys.readouterr().out)["commands"]}


def _codes_on_the_help_page(name: str, capsys: pytest.CaptureFixture[str]) -> list[tuple[int, str]]:
    """The exit codes ``dev-org <name> --help`` prints, read back from its words.

    A command's own codes stand under a heading, parted by semicolons. The
    shared ones stand in one sentence, parted by commas.
    """
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args([name, "--help"])
    page = capsys.readouterr().out
    own = re.search(r"^Exit codes\n((?: {2}.*\n)+)", page, flags=re.MULTILINE)
    shared = re.search(r"^Exit codes: ([^.]+)\.", page, flags=re.MULTILINE)
    found = own or shared
    assert found, f"{name} --help names no exit codes"
    words = " ".join(found[1].split())
    parts = re.split(r"[;,] (?=\d )", words)
    return [(int(code), meaning) for code, meaning in (part.split(" ", 1) for part in parts)]


def test_every_command_lists_its_exit_codes_with_a_meaning(capsys: pytest.CaptureFixture[str]) -> None:
    """Criterion 1: every entry holds a whole number and what it means in words."""
    listed = _listed_commands(capsys)
    assert set(listed) == set(cli.COMMANDS)
    for name, command in listed.items():
        assert command["exit_codes"], f"{name} lists no exit codes"
        for entry in command["exit_codes"]:
            assert set(entry) == {"code", "meaning"}, name
            assert type(entry["code"]) is int, name
            assert re.search(r"[a-z]", entry["meaning"]), name


def test_the_listed_exit_codes_are_those_of_the_help_page(capsys: pytest.CaptureFixture[str]) -> None:
    """Criterion 2: the document and ``--help`` give the same codes for every command."""
    for name, command in _listed_commands(capsys).items():
        listed = [(entry["code"], entry["meaning"]) for entry in command["exit_codes"]]
        assert listed == _codes_on_the_help_page(name, capsys), name


def test_the_fields_the_document_had_are_unchanged() -> None:
    """Criterion 3: beside the exit codes, the document is what it was before them."""
    parser = argparse.ArgumentParser(prog="dev-org")
    show = parser.add_subparsers().add_parser("show", help="one issue")
    show.add_argument("issue", help="the issue number")
    show.add_argument("--as", choices=("text", "json"), help="the form to print")
    show.add_argument("--quiet", "-q", action="store_true", help="print less")
    document = describe(parser)
    assert document["commands"][0].pop("exit_codes")
    assert document == {
        "format": "dev-org.commands.v1",
        "program": "dev-org",
        "commands": [
            {
                "name": "show",
                "purpose": "one issue",
                "arguments": [{"name": "issue", "help": "the issue number", "required": True}],
                "options": [
                    {
                        "name": "--as",
                        "help": "the form to print",
                        "required": False,
                        "flags": ["--as"],
                        "takes_value": True,
                        "choices": ["text", "json"],
                    },
                    {
                        "name": "--quiet",
                        "help": "print less",
                        "required": False,
                        "flags": ["--quiet", "-q"],
                        "takes_value": False,
                    },
                ],
            }
        ],
    }
