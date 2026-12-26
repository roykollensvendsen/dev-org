"""The ``epics-file`` command: the first look over a file of epic drafts (issue #4310, step 4).

A project start writes its epics as drafts; before anything is filed the
operator wants to see what would be filed and in what order. ``dev-org
epics-file --dry-run FILE`` reads a file of epic drafts and prints each
draft's title, the requirement ids it covers and the drafts it waits for by
name, in an order where each comes after the drafts it waits for. A draft that
waits for a name no draft has, or a circle of waits, is refused with the names
involved and nothing is shown. Filing the epics is a later slice, so without
``--dry-run`` the command says filing is not built yet and exits 5.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli_errors, cli_shell
from dev_org.core import epic_drafts

if TYPE_CHECKING:
    import argparse


def epics_file(args: argparse.Namespace) -> int:
    """Show the first look over a file of epic drafts, or say filing is not built.

    ``--dry-run`` reads the file and prints the drafts in waiting order,
    writing nothing to the board. Without ``--dry-run`` filing is not built
    yet, so the command raises that answer and exits 5 (CLI-R32): this slice
    only shows the first look, and filing comes in a later slice.
    """
    if not bool(getattr(args, "dry_run", False)):
        del args  # filing is the later slice; the first look needs --dry-run
        raise cli_errors.CliError(
            "filing epics is not built yet",
            why="this slice only shows the first look; --dry-run prints it",
            next_step="dev-org epics-file --dry-run FILE",
            exit_code=cli_errors.Exit.NOT_BUILT,
            code=cli_errors.Code.NOT_BUILT,
        )
    path = str(getattr(args, "file", "") or "")
    if not path:
        raise cli_shell.usage(
            "no file of epic drafts given",
            why="--dry-run reads the drafts from a FILE",
            next_step="dev-org epics-file --dry-run FILE",
        )
    text = _read_draft_file(path)
    drafts = epic_drafts.read_drafts(text)
    try:
        ordered = epic_drafts.waiting_order(drafts)
    except epic_drafts.EpicDraftsError as error:
        raise cli_shell.failed(str(error)) from error
    _print_first_look(ordered)
    return int(cli_errors.Exit.OK)


def _read_draft_file(path: str) -> str:
    """The text one draft file holds, or an error naming the fault (exit 1)."""
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as error:
        raise cli_shell.failed(
            f"the draft file cannot be read: {path}",
            why=str(error),
            next_step="point the command at a readable markdown file of epic drafts",
        ) from error


def _print_first_look(ordered: tuple[epic_drafts.EpicDraft, ...]) -> None:
    """Print each draft in waiting order: its title, its requirements, its waits."""
    cli_shell.result("The first look — nothing is filed yet:")
    for number, draft in enumerate(ordered, start=1):
        covers = ", ".join(draft.requirements) if draft.requirements else "nothing"
        waits = ", ".join(draft.waits_for) if draft.waits_for else "nothing"
        cli_shell.result(f"  {number}. {draft.title}")
        cli_shell.result(f"     covers {covers}")
        cli_shell.result(f"     waits for {waits}")
    cli_shell.result("Nothing is filed; filing comes in a later slice.")
    sys.stdout.flush()


__all__ = ["epics_file"]
