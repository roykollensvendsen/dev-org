"""The stop command's wiring: it hands the stop the board and clock the composition root chose.

``dev-org stop <issue>`` ends an attempt through the contracts in
:mod:`dev_org.entries.commands.stop.stop_issue` only (ADR-DEV-012). The board folder
setting (``DEVORG_BOARD_DIR``), the folder-backed board that tells its error
as the core's ``BoardWriteError``, and the clock are chosen in
:mod:`dev_org.service.hosts.workspace_wiring` (issue #3530), so neither this module nor the
command imports a gateway module.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from dev_org.entries.commands.stop import stop_issue as command
from dev_org.service.hosts import workspace_wiring
from dev_org.service.hosts.workspace_wiring import BOARD_DIR_ENV

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    #: A reader of the issues that need the operator: None when it cannot read them.
    NeedsYou = Callable[[], frozenset[str] | None]

__all__ = ["BOARD_DIR_ENV", "closing_count", "seams", "stop_issue"]


def seams() -> command.StopSeams:
    """The clock, and the board folder's cards when ``DEVORG_BOARD_DIR`` names one."""
    clock = workspace_wiring.clock()
    return command.StopSeams(board=workspace_wiring.folder_cards(clock), clock=clock)


def stop_issue(args: argparse.Namespace, *, number: int) -> int:
    """``dev-org stop <issue>`` with the adapters this machine is set up for."""
    return command.stop_issue(args, number=number, seams=seams())


def closing_count(number: int, *, hub: NeedsYou) -> str:
    """The stop's last line: what needs the operator now, on the board the stop moved its card on (CLI-R25).

    With ``DEVORG_BOARD_DIR`` set, that is the board folder's "Needs you"
    column; otherwise it is ``hub``, the status view's own reader.
    """
    folder = os.environ.get(BOARD_DIR_ENV, "").strip()
    needs_you = workspace_wiring.folder_needs_you(folder) if folder else hub()
    return command.needs_you_after_stop(number, needs_you)
