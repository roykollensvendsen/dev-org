"""The ``audit`` command: find the four board faults every look finds, on demand (BOARD-R51, issue #6775).

An operator or an agent who suspects the board is wrong should not wait for
the loop's next look. ``dev-org audit`` runs the same four rules once, prints
each finding on one line, and exits 1 when it finds any and 0 when it finds
none. ``--json`` prints one ``dev-org.audit.v1`` object instead. GitHub out of
reach exits 3 (CLI-R8). ``--repair`` runs the older board pass, which repairs
what it may (:mod:`board_pass`).
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from dev_org.entries.cli import cli_shell
from dev_org.entries.cli.cli_shell import unreachable
from dev_org.entries.commands.audit import board_pass
from dev_org.entries.commands.audit.faults import KINDS, Fault, FaultSource, find_faults
from dev_org.entries.commands.audit.look_source import LookSource

if TYPE_CHECKING:
    import argparse

#: The schema of the ``--json`` answer.
SCHEMA = "dev-org.audit.v1"


def _look_source(repo: str) -> FaultSource:
    """The real reads; a test puts a stand-in here."""
    return LookSource(repo)


def audit(args: argparse.Namespace) -> int:
    """Find the four faults once; 1 when any is found, 0 when none; ``--repair`` runs the older pass."""
    if getattr(args, "repair", False):
        return board_pass.audit(args)
    try:
        faults = find_faults(_look_source(board_pass.repo_of(args)), time.time())
    except Exception as error:
        raise unreachable(
            "the board cannot be read",
            why=str(error),
            next_step="install gh and authenticate, or read the board with --repo local:<dir>",
        ) from error
    if getattr(args, "json", False):
        cli_shell.json_result(_document(faults))
    else:
        _print(faults)
    return int(cli_shell.Exit.FAILED) if faults else int(cli_shell.Exit.OK)


def _document(faults: list[Fault]) -> dict[str, object]:
    """The whole answer as one ``dev-org.audit.v1`` object."""
    return {
        "schema": SCHEMA,
        "kinds": list(KINDS),
        "count": len(faults),
        "findings": [fault.document() for fault in faults],
    }


def _print(faults: list[Fault]) -> None:
    """One line per finding, then a closing line with the count."""
    for fault in faults:
        cli_shell.result(fault.line())
    if not faults:
        cli_shell.result("dev-org audit: none of the four board faults.")
        return
    noun = "fault" if len(faults) == 1 else "faults"
    cli_shell.result(f"dev-org audit: {len(faults)} board {noun}.")


__all__ = ["SCHEMA", "audit"]
