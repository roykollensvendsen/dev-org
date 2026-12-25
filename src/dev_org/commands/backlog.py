"""The ``backlog`` command: look up an old issue or pull request without GitHub (issue #4372).

``dev-org backlog show <number>`` prints one entry from the newest backlog
backup in the state folder, saying whether it is an issue or a pull request
and which day's backup it came from. It reads the disk only and makes no call
to GitHub, so it answers while GitHub is down. ``--json`` prints the entry as
one document, in the shape the backup stores it.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org import cli_shell
from dev_org.backlog import lookup

if TYPE_CHECKING:
    import argparse


def backlog(args: argparse.Namespace) -> int:
    """Look up an old issue or pull request in the newest backlog backup.

    ``dev-org backlog show <number>`` prints the entry and says whether it is
    an issue or a pull request; ``--json`` prints it as one document, as the
    backup stores it. Nothing is asked of GitHub. A number the newest backup
    does not hold exits 1 and names that backup's date.
    """
    number = cli_shell.issue_arg(getattr(args, "number", None), command="backlog show")
    as_json = bool(getattr(args, "json", False))
    try:
        entry, backup = lookup.find(number)
    except lookup.NotInBackupError as missing:
        error = _missing(missing)
        if as_json:
            return cli_shell.json_error(error)
        raise error from None
    if as_json:
        cli_shell.result(json.dumps(entry, ensure_ascii=False))
    else:
        for line in lookup.describe(entry, backup):
            cli_shell.result(line)
    return int(cli_shell.Exit.OK)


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
