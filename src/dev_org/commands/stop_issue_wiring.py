"""The stop command's wiring: the one place that names its board and clock adapters (issue #3549).

``dev-org stop <issue>`` ends an attempt through the contracts in
:mod:`dev_org.commands.stop_issue` only (ADR-DEV-012). This module reads the
board folder setting (``DEVORG_BOARD_DIR``), builds the folder-backed board
and the clock, and turns the board folder's own error into the core's
``BoardWriteError``, so the command never imports a gateway module.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from dev_org.commands import stop_issue as command
from dev_org.core.board_states import BoardWriteError
from dev_org.gateway.board_dir import BOARD_DIR_ENV, BoardDirAdapter, BoardDirError
from dev_org.gateway.clock import Clock

if TYPE_CHECKING:
    import argparse

__all__ = ["BOARD_DIR_ENV", "seams", "stop_issue"]


class _FolderCards:
    """The board folder's card writes, with its error told as the core's ``BoardWriteError``."""

    def __init__(self, board: BoardDirAdapter) -> None:
        self._board = board

    def write_card(self, number: int, column: str, now: str) -> None:
        """Move an issue's card on the board folder."""
        try:
            self._board.write_card(number, column, now)
        except BoardDirError as error:
            raise BoardWriteError(str(error)) from error


def seams() -> command.StopSeams:
    """The clock, and the board folder's cards when ``DEVORG_BOARD_DIR`` names one."""
    clock = Clock()
    board_dir = os.environ.get(BOARD_DIR_ENV, "").strip()
    board = _FolderCards(BoardDirAdapter(board_dir, clock)) if board_dir else None
    return command.StopSeams(board=board, clock=clock)


def stop_issue(args: argparse.Namespace, *, number: int) -> int:
    """``dev-org stop <issue>`` with the adapters this machine is set up for."""
    return command.stop_issue(args, number=number, seams=seams())
