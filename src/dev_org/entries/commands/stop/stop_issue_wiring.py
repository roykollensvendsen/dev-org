"""The stop command's wiring: it hands the stop the board and clock the composition root chose.

``dev-org stop <issue>`` ends an attempt through the contracts in
:mod:`dev_org.entries.commands.stop.stop_issue` only (ADR-DEV-012). The board folder
setting (``DEVORG_BOARD_DIR``), the folder-backed board that tells its error
as the core's ``BoardWriteError``, and the clock are chosen in
:mod:`dev_org.service.hosts.workspace_wiring` (issue #3530), so neither this module nor the
command imports a gateway module.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.entries.commands import status
from dev_org.entries.commands.stop import stop_issue as command
from dev_org.service.hosts import workspace_wiring
from dev_org.service.hosts.workspace_wiring import BOARD_DIR_ENV

if TYPE_CHECKING:
    import argparse

__all__ = ["BOARD_DIR_ENV", "needs_you_line", "seams", "stop_issue"]


def seams() -> command.StopSeams:
    """The clock, and the board folder's cards when ``DEVORG_BOARD_DIR`` names one."""
    clock = workspace_wiring.clock()
    return command.StopSeams(board=workspace_wiring.folder_cards(clock), clock=clock)


def stop_issue(args: argparse.Namespace, *, number: int) -> int:
    """``dev-org stop <issue>`` with the adapters this machine is set up for."""
    return command.stop_issue(args, number=number, seams=seams())


def needs_you_line(number: int) -> str:
    """The closing line of a stop: how many things need the operator now (CLI-R25).

    It reads the board through the overview, so it lives here with the wiring,
    never in the stop package's stand-alone parts.
    """
    return status.needs_you_line(status.issue_now(str(number)).needs_you)
