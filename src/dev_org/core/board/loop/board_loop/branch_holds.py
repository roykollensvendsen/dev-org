"""A pushed dev-org branch with no pull request holds the files it changed (issue #6854).

BOARD-R16 and DEL-R15: another issue's pushed branch holds its files until it
merges or closes, because work started beside it would conflict. The board
read names those files on the branch's issue; the pick leaves out every other
issue whose expected files meet them, naming that issue. The branch's own
issue is never held by it, so its next attempt may continue the branch.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.model.board.board_files import declared_files, shared_file

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from dev_org.model.board.board import BoardIssue


def branch_hold_reason(issue: BoardIssue, board: Iterable[BoardIssue]) -> str | None:
    """Why another issue's pushed branch with no pull request holds this one, or None."""
    mine = declared_files(issue)
    for other in board:
        if other.external_id == issue.external_id or not other.branch_files:
            continue
        path = shared_file(mine, other.branch_files)
        if path is not None:
            return f"its expected files overlap #{other.external_id}'s pushed branch with no PR: {path}"
    return None


def hold_for_branches(
    candidates: list[BoardIssue], board: list[BoardIssue], on_skip: Callable[[BoardIssue, str], None]
) -> list[BoardIssue]:
    """The candidates no other issue's bare pushed branch holds; each one left out is named."""
    kept: list[BoardIssue] = []
    for issue in candidates:
        reason = branch_hold_reason(issue, board)
        if reason is None:
            kept.append(issue)
        else:
            on_skip(issue, reason)
    return kept


__all__ = ["branch_hold_reason", "hold_for_branches"]
