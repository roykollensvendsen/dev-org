"""Every command in the command table has an example a test runs (CLI-R31, issue #6031).

The documented-commands test runs each ``$ dev-org ...`` line a page holds in
a ``console`` block, but it could not tell when a command had no such line at
all. This test reads the command table itself (CLI-R30), as the program prints
it in its ``dev-org.commands.v1`` document, and names each command that no run
example starts with. ``dev-org --help --json`` is to print the same document
(CLI-R49) once built; until then ``dev-org commands --json`` prints it.

A command help marks ``(not built yet)`` (CLI-R32) has nothing to show yet,
so it is left out of the rule, and the failure says which ones were.
"""

from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess

import pytest
from tests.test_documented_commands import CASES, ROOT

#: The mark help puts after a command the specification names but the product lacks (CLI-R32).
NOT_BUILT_MARK = "(not built yet)"
#: A word before the command that sets its environment, such as ``HOME=/tmp/x``.
ENVIRONMENT_WORD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def command_table() -> list[dict[str, str]]:
    """Each command of the table, read from the program as an agent reads it."""
    printed = subprocess.run(
        ["dev-org", "commands", "--json"], capture_output=True, text=True, cwd=ROOT, check=True, timeout=120
    )
    table: list[dict[str, str]] = json.loads(printed.stdout)["commands"]
    return table


def without_environment(command: str) -> str:
    """The command line after the ``NAME=value`` words that set its environment.

    ``DEVORG_PG_DSN="host=localhost port=1" dev-org flow`` runs ``dev-org flow``.
    """
    words = shlex.split(command)
    while words and ENVIRONMENT_WORD.match(words[0]):
        words.pop(0)
    return " ".join(words)


def has_example(name: str, commands: list[str]) -> bool:
    """Whether a run example starts with ``dev-org <name>``, as a whole word."""
    head = f"dev-org {name}"
    lines = [without_environment(command) for command in commands]
    return any(line == head or line.startswith(head + " ") for line in lines)


def without_example(table: list[dict[str, str]], commands: list[str]) -> tuple[list[str], list[str]]:
    """The commands no example starts with, and the not-built ones the rule leaves out."""
    missing = [c["name"] for c in table if not has_example(c["name"], commands)]
    left_out = [name for name in missing if _purpose(table, name).endswith(NOT_BUILT_MARK)]
    return [name for name in missing if name not in left_out], left_out


def _purpose(table: list[dict[str, str]], name: str) -> str:
    return next(c["purpose"] for c in table if c["name"] == name)


def message(missing: list[str], left_out: list[str]) -> str:
    """What the test says: the commands that lack an example, and those it left out."""
    said = "no example a test runs starts with: " + ", ".join(f"dev-org {name}" for name in missing)
    said += "\nadd a ```console block with `$ dev-org <command>` to the page that owns each one"
    if left_out:
        said += f"\nleft out, marked {NOT_BUILT_MARK} (CLI-R32): " + ", ".join(left_out)
    return said


@pytest.mark.skipif(shutil.which("dev-org") is None, reason="the command is not installed")
def test_every_command_has_an_example_a_test_runs() -> None:
    missing, left_out = without_example(command_table(), [command for _, command, _ in CASES])
    assert not missing, message(missing, left_out)


def test_a_command_not_built_yet_needs_no_example() -> None:
    table = [
        {"name": "stop", "purpose": f"stop the loop {NOT_BUILT_MARK}"},
        {"name": "status", "purpose": "the overview"},
        {"name": "stats", "purpose": "how development goes"},
    ]
    missing, left_out = without_example(table, ['HOME="/tmp/a b" dev-org status --json', "dev-org statsx"])
    assert missing == ["stats"], "a built command without an example must still be named"
    assert left_out == ["stop"], "a command not built yet is left out of the rule"
    said = message(missing, left_out)
    assert "dev-org stats" in said
    assert f"left out, marked {NOT_BUILT_MARK} (CLI-R32): stop" in said
