"""The positional arguments each dev-org command takes, in one table (CLI-R1).

The parser the command line builds reads this table beside the option table
in :mod:`dev_org.entries.cli.command_options`, so the command line itself holds no data.
"""

from __future__ import annotations

import argparse
from typing import Any

__all__ = ["POSITIONALS"]

#: The positionals each command takes, as ``(dest, argparse kwargs)`` — one
#: tuple per command, or a list of them for a command that takes more than one
#: (``answer`` takes the issue number and then the text, CLI-R1). A command not
#: listed takes no positional; ``show`` and ``transcript`` share the issue
#: number positional (CLI-R1).
POSITIONALS: dict[str, tuple[str, dict[str, Any]] | list[tuple[str, dict[str, Any]]]] = {
    "diagnose": (
        "what",
        {
            "nargs": "?",
            "choices": ("flow",),
            "default": "flow",
            "help": "what to diagnose: flow, why merges fell",
        },
    ),
    "completion": (
        "shell",
        {
            "nargs": "?",
            "choices": ("bash", "zsh"),
            "default": "bash",
            "help": "the shell to print a completion script for (default bash)",
        },
    ),
    "docs": (
        "action",
        {
            "nargs": "?",
            "choices": ("owners",),
            "default": "owners",
            "help": "owners (default): who owns what",
        },
    ),
    "modules": (
        "folder",
        {"nargs": "?", "default": None, "help": "a folder whose files to list, each with its first sentence"},
    ),
    "who": (
        "target",
        {"nargs": "?", "default": ".", "help": "a path, or an issue whose expected files to look up"},
    ),
    "tests": (
        "verb",
        {"nargs": "?", "choices": ("owners",), "default": "owners", "help": "owners: the owner of each test"},
    ),
    "move": [
        ("source", {"nargs": "?", "help": "the module the symbol is in, as a path"}),
        ("name", {"nargs": "?", "help": "the function, class or variable to move"}),
        ("target", {"nargs": "?", "help": "the module to move it to, as a path"}),
    ],
    "knowledge": (
        "action",
        {
            "nargs": "?",
            "choices": ("share", "query"),
            "default": "query",
            "help": "share a record or query the memory (default query)",
        },
    ),
    "import": ("file", {"nargs": "?", "help": "the dev-org.work.v2 file an export wrote"}),
    "backlog": [
        (
            "action",
            {
                "nargs": "?",
                "choices": ("show", "diff", "differences", "edit", "import", "export"),
                "default": "show",
                "help": "show: print one entry from the newest backlog backup; "
                "diff: name each open issue whose stored task differs; "
                "differences: name each task on one side only or differing, exiting 1 while one does; "
                "edit: change a task on the board and in the store; "
                "import: copy every GitHub issue and its comments into the store, "
                "or read the export file named after it into an empty store; "
                "export: write every stored task and its history to the file named after it",
            },
        ),
        (
            "number",
            {
                "nargs": "?",
                "help": "the number of the issue or pull request to show or edit, "
                "or the file to export to or import from",
            },
        ),
    ],
    "sandbox": (
        "action",
        {
            "nargs": "?",
            "choices": ("run",),
            "default": "run",
            "help": "run: one job in a rented room, with its result brought home (default run)",
        },
    ),
    "scenario": (
        "action",
        {
            "nargs": "?",
            "choices": ("reset", "run"),
            "default": "reset",
            "help": "reset: bring a test project back to its start; run: reset, loop, report (default reset)",
        },
    ),
    "sessions": (
        "verb",
        {
            "nargs": "?",
            "choices": ("register", "revoke", "list"),
            "help": "register, revoke, or list client sessions (default list)",
        },
    ),
    "deploy": (
        "host",
        {"nargs": "?", "help": "the machine to deploy to, as ssh reaches it: a host name or user@address"},
    ),
    # A bare ``dev-org deliver 17`` is the form every next step prints; the
    # suppressed default leaves ``--issue 17`` its own value when it is absent.
    "deliver": ("issue", {"nargs": "?", "default": argparse.SUPPRESS, "help": "the issue number to deliver"}),
    "api": ("action", {"nargs": "?", "help": "serve: listen on the local API socket (hub only)"}),
    "ready-check": ("issue", {"nargs": "?", "help": "the issue number whose readiness to report"}),
    "issue": [
        ("action", {"nargs": "?", "choices": ("edit", "create"), "help": "edit a body, or create an issue"}),
        ("number", {"nargs": "?", "help": "the issue number whose body to replace"}),
    ],
    "issue-check": ("issue", {"nargs": "?", "help": "the issue number whose grammar to check"}),
    "show": ("issue", {"nargs": "?", "help": "the issue number to show or read"}),
    "transcript": ("issue", {"nargs": "?", "help": "the issue number to show or read"}),
    "follow": (
        "issue",
        {"nargs": "?", "help": "the issue to wait on with --until <state>"},
    ),
    "log": (
        "issue",
        {"nargs": "?", "help": "the issue number whose events to show (the whole log when absent)"},
    ),
    "lookup": [
        (
            "kind",
            {
                "nargs": "?",
                "choices": ("issue", "pr"),
                "default": "issue",
                "help": "issue or pr: which kind of task to read from dev-org's own copy",
            },
        ),
        ("number", {"nargs": "?", "help": "the number of the issue or pull request to read"}),
    ],
    "login": (
        "client",
        {
            "nargs": "?",
            "choices": ("voice",),
            "default": "voice",
            "help": "the client to sign in (only voice is built)",
        },
    ),
    "approve": ("issue", {"nargs": "?", "help": "the issue number whose newest split proposal to carry out"}),
    "attach": ("issue", {"nargs": "?", "help": "the issue number whose delivery window to show"}),
    # ``answer`` takes the issue number and then the answer text (CLI-R1): the
    # words after the issue, joined with one space.
    "answer": [
        ("issue", {"nargs": "?", "help": "the issue number whose question to answer"}),
        ("words", {"nargs": "*", "help": "your answer (CLI-R1)"}),
    ],
    "say": [
        ("issue", {"nargs": "?", "help": "the issue number whose running delivery hears your words"}),
        ("words", {"nargs": "*", "help": "your words (CLI-R1)"}),
    ],
    "stop": ("issue", {"nargs": "?", "help": "the issue number whose running attempt to end"}),
    "iteration": [
        (
            "verb",
            {
                "nargs": "?",
                "choices": ("report",),
                "default": "report",
                "help": "report: print the iteration's report, writing nothing",
            },
        ),
        ("number", {"nargs": "?", "help": "the iteration's number, as in its milestone Iteration <n>"}),
    ],
    "inbox": [
        (
            "verb",
            {
                "nargs": "?",
                "choices": ("accept",),
                "help": "accept: take an edited issue from outside as it reads now",
            },
        ),
        ("issue", {"nargs": "?", "type": int, "help": "the issue number to accept"}),
    ],
    "epics-file": ("file", {"nargs": "?", "help": "the Markdown file with one ## Epic: heading per epic"}),
    "project": (
        "verb",
        {
            "nargs": "?",
            "choices": ("requirements",),
            "default": "requirements",
            "help": "requirements: list each requirement of the specification no epic names",
        },
    ),
}
