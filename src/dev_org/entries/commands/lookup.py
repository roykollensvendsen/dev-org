"""The ``lookup`` command: read an old issue or pull request without GitHub (issue #4377).

``dev-org lookup issue <n>`` and ``dev-org lookup pr <n>`` print one task's
title, state, links and body from dev-org's own copy: the newest backlog
backup in the state folder, which :mod:`dev_org.foundation.archive.backlog.lookup` reads. Nothing
is asked of GitHub, so the history a delivery needs stays readable while
GitHub is down. ``--json`` prints the same task as one document.

A number the copy does not hold, or one that is the other kind of task,
exits 1 and names the day the copy was last refreshed.
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any

from dev_org.entries.cli import backlog
from dev_org.foundation.archive.backlog import lookup as copy
from dev_org.service.loop import cli_errors

if TYPE_CHECKING:
    import argparse

#: The word typed on the command line -> the kind the backup stores.
KINDS = {"issue": "issue", "pr": "pull_request"}


def lookup(args: argparse.Namespace) -> int:
    """Print one issue or pull request from dev-org's own copy, never from GitHub.

    The printing, text or ``--json``, is the ``backlog`` command's; this
    command adds only the check that the task is the kind that was asked for.
    """
    typed = str(getattr(args, "kind", None) or "issue")
    return backlog.print_entry(args, command=f"lookup {typed}", find=partial(_find, KINDS[typed]))


def _find(kind: str, number: int) -> tuple[dict[str, Any], copy.Backup]:
    """The task of ``kind`` with ``number`` in the newest copy, or the error that says why not."""
    try:
        entry, backup = copy.find(number)
    except copy.NotInBackupError as missing:
        raise _missing(missing) from None
    if entry.get("kind") != kind:
        raise cli_errors.no_such_issue(
            f"#{number} is {_article(copy.kind_name(entry))}, not {_article(copy.KIND_NAMES[kind])}",
            why=f"dev-org's own copy was last refreshed on {backup.taken}",
            next_step=f"dev-org lookup {_typed(entry)} {number}",
        )
    return entry, backup


def _missing(missing: copy.NotInBackupError) -> cli_errors.CliError:
    """The error for a number the copy lacks, naming when the copy was last refreshed."""
    if missing.taken is None:
        why = f"dev-org's own copy has never been refreshed: {copy.backup_dir()} holds no backup"
    else:
        why = f"dev-org's own copy was last refreshed on {missing.taken}"
    return cli_errors.no_such_issue(
        f"#{missing.number} is not in dev-org's own copy",
        why=why,
        next_step=f"dev-org show {missing.number} reads it from GitHub",
    )


def _article(noun: str) -> str:
    """The noun with ``a`` or ``an`` before it."""
    return f"{'an' if noun[:1] in 'aeiou' else 'a'} {noun}"


def _typed(entry: dict[str, Any]) -> str:
    """The word to type for the entry's own kind."""
    return "pr" if entry.get("kind") == "pull_request" else "issue"
