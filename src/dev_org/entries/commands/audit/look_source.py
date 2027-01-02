"""Where ``dev-org audit`` reads the four board faults from: the board, the pull requests and the trace.

The board, the pull requests and the trace rows come through the older board
pass's source, so both passes read GitHub the same way. The merged pull
requests that left their issue open come from the stall watch's own memory,
which the loop writes at each look.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.observe.watch import stall_memory
from dev_org.entries.commands.audit import board_pass

if TYPE_CHECKING:
    from dev_org.core.observe.watch.audit_door import BoardIssue, OpenHold, TraceRow


class LookSource:
    """The four faults' reads for one repository; ``open_issues`` raises when GitHub is out of reach."""

    def __init__(self, repo: str) -> None:
        """Nothing read yet; each read goes to GitHub or the trace when called."""
        self._board = board_pass.board_source(repo)

    def open_issues(self) -> list[BoardIssue]:
        """The open issues, read as the older pass reads them."""
        return self._board.open_issues()

    def open_holds(self) -> list[OpenHold]:
        """dev-org's own open pull requests and branches; empty when they cannot be read."""
        return self._board.open_holds()

    def closed_issue_numbers(self) -> set[str]:
        """The closed issues' numbers; empty when they cannot be read."""
        return self._board.closed_issue_numbers()

    def stalls(self) -> list[dict[str, object]]:
        """The open stalls the loop's stall watch keeps in its own memory."""
        return stall_memory.open_stalls(datetime.now(UTC))

    def trace(self) -> list[TraceRow]:
        """Each delivery's state and newest event time in the trace."""
        return self._board.trace()


__all__ = ["LookSource"]
