"""An issue whose open pull request waits for a human is never delivered again (issue #6790).

A pull request labelled ``needs:human`` waits for the owner, so the merge pass
leaves it alone. On 02.01 the loop still started issue #6756 again while
PR #6781 waited that way, and opened PR #6786 for the same issue. The board
read names such a pull request on its issue; the pick leaves the issue out
with that reason until the pull request is closed or loses the label.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.model.board.board import BoardIssue


def human_wait_reason(issue: BoardIssue) -> str | None:
    """Why the issue waits for a human's answer on its open pull request, or None."""
    if not issue.human_wait_pr:
        return None
    return f"PR #{issue.human_wait_pr} waits for a human (needs:human)"


def hold_for_human(
    candidates: list[BoardIssue], on_skip: Callable[[BoardIssue, str], None]
) -> list[BoardIssue]:
    """The candidates without a pull request that waits for a human; each one left out is named."""
    kept: list[BoardIssue] = []
    for issue in candidates:
        reason = human_wait_reason(issue)
        if reason is None:
            kept.append(issue)
        else:
            on_skip(issue, reason)
    return kept


__all__ = ["hold_for_human", "human_wait_reason"]
