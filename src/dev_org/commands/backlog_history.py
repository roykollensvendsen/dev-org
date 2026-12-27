"""``dev-org backlog import`` without a file: copy the whole GitHub issue history (issue #4288).

This is where the ``backlog`` command enters. ``import`` without ``--file``
reads every issue of the hub's repository through the GitHub adapter the
reading commands use, saves each one with its comments, dates and authors in
dev-org's own store, and prints the counts on both sides with each issue
still missing. Stopped halfway, the same command goes on where it was. Every
other action, and ``import --file``, is the ``backlog`` command's own, but
``show`` first prints the store's copy of an issue or pull request (issue #4289).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import board_wiring, cli_errors, cli_shell, hub_repo, hub_store
from dev_org.commands import backlog, backlog_stored, durable_store
from dev_org.core.backlog_import import READ_FAILURES, Pacer, Trust, import_history

if TYPE_CHECKING:
    import argparse

#: The command that goes on where a stopped run left off.
AGAIN = "dev-org backlog import"


def backlog_command(args: argparse.Namespace) -> int:
    """Copy the issue history for ``import`` without a file; hand every other action to ``backlog``."""
    if getattr(args, "action", None) == "import" and not getattr(args, "file", None):
        return import_from_github()
    if _is_show(args) and show_stored(args):
        return int(cli_shell.Exit.OK)
    return backlog.backlog(args)


def _is_show(args: argparse.Namespace) -> bool:
    """Whether the typed action is ``show`` for people, not ``--json``."""
    return getattr(args, "action", None) in {None, "show"} and not getattr(args, "json", False)


def show_stored(args: argparse.Namespace) -> bool:
    """Print the typed number from dev-org's store; False when the store lacks it (issue #4289)."""
    number = cli_shell.issue_arg(getattr(args, "number", None), command="backlog show")
    lines = backlog_stored.stored_lines(number)
    for line in lines or []:
        cli_shell.result(line)
    return lines is not None


def import_from_github() -> int:
    """Copy every issue into the store and print both sides; exit 1 while one is missing."""
    repo = hub_repo.hub_repository()
    source = board_wiring.delivery_board(repo)
    store = durable_store.open_store()
    if store is None:
        raise cli_errors.log_unreadable()
    trust = Trust(owner=repo.split("/", maxsplit=1)[0])
    try:
        report = import_history(source, store, trust=trust, pacer=Pacer(source), at=datetime.now(UTC))
    except hub_store.UNREACHABLE as error:
        raise cli_errors.unreachable(
            "the store cannot be written", why=str(error)[:200], next_step="dev-org doctor"
        ) from None
    except READ_FAILURES as error:
        raise cli_errors.unreachable(
            "GitHub's issues cannot be read", why=str(error)[:200], next_step=AGAIN
        ) from None
    for line in report.lines():
        cli_shell.result(line)
    return int(cli_shell.Exit.FAILED if report.missing else cli_shell.Exit.OK)


__all__ = ["backlog_command", "import_from_github"]
