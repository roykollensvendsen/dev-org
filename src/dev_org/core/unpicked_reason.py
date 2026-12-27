"""Why the loop leaves an open issue it has already touched this run (issue #1213).

The board loop drops two kinds of open issue from its candidates before the
selection sees them: an issue it has started this run (running, delivered,
failed or parked) and an issue a failed attempt holds back a few looks before
its retry. Neither has a readiness gap, so the readiness reasons say nothing
about them, and on 16 December issue #1200 sat ready on the board for hours
with no ``loop.skipped`` naming it. These functions word the reason for each,
so every open issue the loop reads is either picked or named with a reason.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence


def started_reason(
    *, running: bool, attempts: int | None, reasons: Sequence[str], delivered: str | None = None
) -> str:
    """The reason an issue this run already started is not picked again.

    ``running`` says a lane is delivering it now, ``attempts`` how many of its
    attempts failed this run (None when none failed) and ``reasons`` the
    failure codes they carried. ``delivered`` words how its last delivery
    ended, from :func:`waits_for_pr_reason` or :func:`empty_reason`; an
    earlier failed attempt says nothing about that delivery (issue #5186).
    """
    if running:
        return "a delivery of this issue is running in this loop now"
    if delivered is not None:
        return delivered
    if attempts is not None:
        named = ", ".join(reasons) if reasons else "no reason code"
        return f"parked for this run after {attempts} failed attempt(s) ({named})"
    return "already delivered in this run; the next look reads how it ended"


def waits_for_pr_reason(pr: str, *, shown: bool) -> str:
    """The reason a delivered issue waits for its pull request ``pr`` (issue #5186).

    ``shown`` says the last look saw it open. ``pr`` is empty when the board
    shows an open pull request that the delivery itself did not name.
    """
    named = f"PR #{pr}" if pr else "pull request"
    if shown:
        return f"already delivered in this run; it waits for its open {named}"
    return f"already delivered in this run; the board does not show its {named} yet"


def empty_reason(count: int) -> str:
    """The reason an issue is parked after ``count`` deliveries that opened no pull request (issue #5186)."""
    return f"parked for this run after {count} empty deliveries that opened no pull request"


def retry_hold_reason(held_until: int | None, look: int) -> str | None:
    """The reason a failed issue waits before its retry, or None once it may be picked."""
    if held_until is None or look >= held_until:
        return None
    return f"held {held_until - look} more look(s) before the retry of a failed attempt"
