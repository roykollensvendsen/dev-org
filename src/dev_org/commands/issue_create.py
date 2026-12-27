"""``dev-org issue create``: an agent opens a new issue through dev-org (issue #5180).

The core's board door judges the title and the body by the slice grammar of
BOARD-R4; it lists every fault and opens nothing, or opens the issue through
the board contract. The board wiring chooses the adapter (ADR-DEV-012).
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from dev_org import board_wiring, cli_shell, cli_view, hub_repo
from dev_org.core import board_front

if TYPE_CHECKING:
    import argparse


def create(args: argparse.Namespace, body: str) -> int:
    """Open one issue from ``--title`` and the body, once the grammar passes both; exit 1 on a fault."""
    title = str(getattr(args, "title", None) or "")
    board = board_wiring.show_board(str(getattr(args, "repo", None) or hub_repo.hub_repository()))
    if board is None:
        raise cli_shell.unreachable(
            "the board cannot be written", why="no GitHub App is set up here", next_step="dev-org doctor"
        )
    outcome = board_front.create_issue(board, title, body)
    if outcome.faults:
        cli_shell.result("no issue was opened: the title or the body breaks the grammar")
        for fault in outcome.faults:
            cli_shell.result(f"  {fault}")
        return int(cli_shell.Exit.FAILED)
    for line in created_lines(outcome.issue or {}, datetime.now().astimezone()):
        cli_shell.result(line)
    return int(cli_shell.Exit.OK)


def created_lines(row: dict[str, object], now: datetime) -> list[str]:
    """What was done and when, then the new issue's two lines (CLI-R25)."""
    number = row.get("number")
    when = f"{cli_view.clock(now)} {cli_view.zone_name(now)}".strip()
    lines = len(str(row.get("body") or "").splitlines())
    return [
        f"opened #{number} at {when}",
        f"#{number} {row.get('title') or ''}".rstrip(),
        f"open, its body {lines} lines",
    ]


__all__ = ["create", "created_lines"]
