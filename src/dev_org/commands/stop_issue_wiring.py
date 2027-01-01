"""The stop command's wiring: it hands the stop the board and clock the composition root chose.

``dev-org stop <issue>`` ends an attempt through the contracts in
:mod:`dev_org.commands.stop_issue` only (ADR-DEV-012). The board folder
setting (``DEVORG_BOARD_DIR``), the folder-backed board that tells its error
as the core's ``BoardWriteError``, and the clock are chosen in
:mod:`dev_org.workspace_wiring` (issue #3530), so neither this module nor the
command imports a gateway module.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import workspace_wiring
from dev_org.commands import status
from dev_org.commands import stop_issue as command
from dev_org.workspace_wiring import BOARD_DIR_ENV

if TYPE_CHECKING:
    import argparse

__all__ = ["BOARD_DIR_ENV", "seams", "stop_issue"]


def seams() -> command.StopSeams:
    """The clock, the board folder's cards when ``DEVORG_BOARD_DIR`` names one, and the needs-you reader.

    The reader is the status overview's own, so a stop ends on the count
    ``dev-org answer`` and ``dev-org status`` give (CLI-R25).
    """
    clock = workspace_wiring.clock()
    return command.StopSeams(
        board=workspace_wiring.folder_cards(clock), clock=clock, needs_you=status.needs_you_numbers
    )


def stop_issue(args: argparse.Namespace, *, number: int) -> int:
    """``dev-org stop <issue>`` with the adapters this machine is set up for."""
    return command.stop_issue(args, number=number, seams=seams())
