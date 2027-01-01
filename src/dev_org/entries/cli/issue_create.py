"""``dev-org issue create``: an agent opens a new issue through dev-org (issue #5180).

The core's board door judges the title and the body by the slice grammar of
BOARD-R4; it lists every fault and opens nothing, or opens the issue through
the board contract. The board wiring chooses the adapter (ADR-DEV-012).
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from dev_org.entries.cli import cli_shell, cli_view

if TYPE_CHECKING:
    from dev_org.core.board.issues.board_front import BodyEdit


def report(outcome: BodyEdit) -> int:
    """Print what opening the issue came to: every fault and exit 1, or the new issue."""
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


__all__ = ["created_lines", "report"]
