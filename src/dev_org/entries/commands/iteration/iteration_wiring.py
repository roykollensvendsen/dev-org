"""The iteration command's wiring: the one place that opens its board (issue #3550).

``dev-org iteration report <n>`` reads its milestone through the board
contract only (``gateway@1``, ADR-DEV-012). Opening the board lives here: the
board wiring chooses and builds it (issue #3685), the GitHub adapter from the
GitHub App's id and key, or the file board for ``local:<dir>``, so the
command never imports an adapter of its own.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.entries.cli import iteration as command
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    import argparse

    from dev_org.model.contracts.adapter_contracts.board import MilestoneBoard


def github_board(repo: str) -> MilestoneBoard:
    """The board of ``repo`` the board wiring chose: GitHub as the App, or a ``local:`` file board."""
    board = board_wiring.show_board(repo)
    if board is None:
        msg = "the GitHub App id or key is missing"
        raise RuntimeError(msg)
    return board


def iteration(args: argparse.Namespace) -> int:
    """Run the iteration command against the board the board wiring chose."""
    return command.iteration(args, open_board=github_board)
