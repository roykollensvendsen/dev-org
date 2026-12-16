"""An issue whose delivery already merged is closed, never picked again (issue #1192).

On 16 December PR #1163, the delivery of issue #1149, merged with a draft's
text that left out the line closing the issue. Issue #1149 stayed open, and
two hours later the loop picked it again and spent an attempt on work already
on main. The ready-PR guard (issue #1138) stops a delivery when an open, ready
pull request holds the branch, but not when that pull request has merged.

Before the loop picks, it reads the recently closed pull requests once and
looks for a merged one from each open issue's own branch. Such an issue is
closed with a comment naming the pull request, and ``loop.closed_delivered``
is written with both numbers. A pull request closed without merging changes
nothing. A merged draft's text ("Part of #N") is not trusted to keep the issue
open: that text is exactly what left issue #1149 open by mistake, and a draft
is never merged as it is.

This module is pure policy over callables (ADR-DEV-012): the caller wires how
GitHub is read and how an issue is closed; the core knows only the shapes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.delivery import branch_for_pick

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.core.board import BoardIssue

#: The trace event written when an open issue is closed as already delivered.
CLOSED_DELIVERED = "loop.closed_delivered"
#: The trace event written when closing such an issue failed.
CLOSE_FAILED = "loop.close_delivered_failed"


def merged_pr_for(issue: BoardIssue, closed_prs: Sequence[Mapping[str, object]]) -> str | None:
    """The number of a merged pull request from the issue's own branch, or None.

    A pull request closed without merging is not counted: the issue is picked
    as before.
    """
    branch = branch_for_pick(issue)
    for pr in closed_prs:
        if str(pr.get("branch") or "") == branch and pr.get("merged"):
            return str(pr.get("number") or "") or None
    return None


def close_comment(pr: str) -> str:
    """The comment left on an issue closed because its pull request already merged."""
    return (
        f"PR #{pr} from this issue's branch is already merged, so the work is on main. "
        "Closing this issue instead of starting another attempt (issue #1192)."
    )


def close_delivered(
    issues: list[BoardIssue],
    *,
    read_closed: Callable[[], Sequence[Mapping[str, object]]],
    close: Callable[[str, str], None],
    emit: Callable[[str, dict[str, object]], None],
) -> list[BoardIssue]:
    """Close every open issue whose merged pull request already delivered it.

    Returns the issues left to pick from. When the closed pull requests
    cannot be read, every issue is returned unchanged, as before this guard.
    An issue whose close fails is still left out of this look, since its work
    is on main, and the failure is written to the trace.
    """
    if not issues:
        return issues
    try:
        closed_prs = read_closed()
    except OSError, RuntimeError, TypeError, ValueError:
        return issues
    remaining: list[BoardIssue] = []
    for issue in issues:
        pr = merged_pr_for(issue, closed_prs)
        if pr is None:
            remaining.append(issue)
            continue
        payload: dict[str, object] = {"external_id": issue.external_id, "issue": issue.external_id, "pr": pr}
        try:
            close(issue.external_id, close_comment(pr))
        except (OSError, RuntimeError, TypeError, ValueError) as error:
            emit(CLOSE_FAILED, {**payload, "error": str(error)})
            continue
        emit(CLOSED_DELIVERED, payload)
    return remaining


def closing_fetch(
    fetch: Callable[[], list[BoardIssue]],
    *,
    read_closed: Callable[[], Sequence[Mapping[str, object]]],
    close: Callable[[str, str], None],
    emit: Callable[[str, dict[str, object]], None],
) -> Callable[[], list[BoardIssue]]:
    """Wrap the loop's board read so an already delivered issue never reaches the pick."""

    def fetch_open() -> list[BoardIssue]:
        return close_delivered(fetch(), read_closed=read_closed, close=close, emit=emit)

    return fetch_open


__all__ = [
    "CLOSED_DELIVERED",
    "CLOSE_FAILED",
    "close_comment",
    "close_delivered",
    "closing_fetch",
    "merged_pr_for",
]
