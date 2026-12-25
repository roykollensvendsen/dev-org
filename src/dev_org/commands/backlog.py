"""The ``backlog`` command: look up an old issue or pull request without GitHub (issue #4372).

``dev-org backlog show <number>`` prints one entry from the newest backlog
backup in the state folder, saying whether it is an issue or a pull request
and which day's backup it came from. It reads the disk only and makes no call
to GitHub, so it answers while GitHub is down. ``--json`` prints the entry as
one document, in the shape the backup stores it.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from dev_org import cli_shell
from dev_org.backlog import lookup

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    #: Finds the entry for a number, or raises the command's error for it.
    Finder = Callable[[int], tuple[dict[str, Any], lookup.Backup]]


def backlog(args: argparse.Namespace) -> int:
    """Look up an old issue or pull request in the newest backlog backup.

    ``dev-org backlog show <number>`` prints the entry and says whether it is
    an issue or a pull request; ``--json`` prints it as one document, as the
    backup stores it. Nothing is asked of GitHub. A number the newest backup
    does not hold exits 1 and names that backup's date.
    """
    return print_entry(args, command="backlog show", find=_find)


def print_entry(args: argparse.Namespace, *, command: str, find: Finder) -> int:
    """Print the entry ``find`` gives for the typed number, or the error it raises.

    Shared with ``dev-org lookup`` (issue #4377), which brings its own
    ``find`` that also checks the kind of task.
    """
    number = cli_shell.issue_arg(getattr(args, "number", None), command=command)
    as_json = bool(getattr(args, "json", False))
    try:
        entry, backup = find(number)
    except cli_shell.CliError as error:
        if as_json:
            return cli_shell.json_error(error)
        raise
    if as_json:
        cli_shell.result(json.dumps(entry, ensure_ascii=False))
    else:
        for line in lookup.describe(entry, backup):
            cli_shell.result(line)
    return int(cli_shell.Exit.OK)


def _find(number: int) -> tuple[dict[str, Any], lookup.Backup]:
    """The entry with ``number`` in the newest backup, or the error naming that backup."""
    try:
        return lookup.find(number)
    except lookup.NotInBackupError as missing:
        raise _missing(missing) from None


def _missing(missing: lookup.NotInBackupError) -> cli_shell.CliError:
    """The error for a number the backup lacks, naming the newest backup's date."""
    if missing.taken is None:
        why = f"there is no backlog backup in {lookup.backup_dir()} yet"
    else:
        why = f"the newest backlog backup is from {missing.taken}"
    return cli_shell.no_such_issue(
        f"#{missing.number} is not in the backlog backup",
        why=why,
        next_step=f"dev-org show {missing.number} reads it from GitHub",
    )
