"""Fixes first: while three of the loop's own pull requests wait for a retry, start nothing new (issue #6675).

When CI fails, the loop drafts the pull request and a new attempt on its issue
has to fix it. On 01.01 five such pull requests waited four to five hours
while the loop kept starting new issues, and each new one added to the pile.
A pull request that is nearly done is worth more than new work, so at
:data:`FIX_HOLD_AT` waiting fixes a free lane only takes a fix.

The hold is journaled once when it begins or its list changes
(:data:`HELD_EVENT`), and once when it ends (:data:`CLEARED_EVENT`), so
``dev-org status`` can name it without the trail repeating it every look.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.board.loop.fix_hold import CLEARED_EVENT, HELD_EVENT

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from dev_org.model.board.board import BoardIssue

#: At this many of its own pull requests waiting for a retry, the loop starts no new issue.
FIX_HOLD_AT = 3


@dataclass(frozen=True)
class WaitingFix:
    """An issue whose own pull request was sent back and waits for a lane to fix it."""

    external_id: str
    pr: str | None  # None when the send-back did not name it


def hold_reason(fixes: Iterable[WaitingFix]) -> str:
    """The reason each new issue waits while the hold stands, naming the pull requests."""
    names = ", ".join(f"PR #{fix.pr}" if fix.pr else f"issue #{fix.external_id}'s PR" for fix in fixes)
    return f"{FIX_HOLD_AT} or more of the loop's pull requests wait for a fix first: {names}"


def hold_for_fixes(
    candidates: list[BoardIssue],
    fixes: tuple[WaitingFix, ...],
    on_skip: Callable[[BoardIssue, str], None],
) -> list[BoardIssue]:
    """The candidates a lane may take: all below the hold, only fixes at it.

    Each new candidate, holding no pull request yet, is named with
    :func:`hold_reason`; an issue holding one keeps its own reason.
    """
    if len(fixes) < FIX_HOLD_AT:
        return candidates
    reason = hold_reason(fixes)
    for issue in candidates:
        if not issue.continues_own_pr and not issue.has_open_pr:
            on_skip(issue, reason)
    return [issue for issue in candidates if issue.continues_own_pr]


def journal_change(
    before: tuple[WaitingFix, ...],
    now: tuple[WaitingFix, ...],
    emit: Callable[[str, dict[str, object]], None],
) -> None:
    """Write the hold when it begins or its list changes, and its end when it ends."""
    held_before, held_now = len(before) >= FIX_HOLD_AT, len(now) >= FIX_HOLD_AT
    if held_now and before != now:
        prs = [fix.pr for fix in now if fix.pr]
        emit(HELD_EVENT, {"prs": prs, "issues": [fix.external_id for fix in now], "reason": hold_reason(now)})
    elif held_before and not held_now:
        emit(CLEARED_EVENT, {"waiting": len(now)})


__all__ = [
    "CLEARED_EVENT",
    "FIX_HOLD_AT",
    "HELD_EVENT",
    "WaitingFix",
    "hold_for_fixes",
    "hold_reason",
    "journal_change",
]
