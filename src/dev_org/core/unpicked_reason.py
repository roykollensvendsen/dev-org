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


def started_reason(*, running: bool, attempts: int | None, reasons: Sequence[str]) -> str:
    """The reason an issue this run already started is not picked again.

    ``running`` says a lane is delivering it now, ``attempts`` how many of its
    attempts failed this run (None when none failed) and ``reasons`` the
    failure codes they carried.
    """
    if running:
        return "a delivery of this issue is running in this loop now"
    if attempts is not None:
        named = ", ".join(reasons) if reasons else "no reason code"
        return f"parked for this run after {attempts} failed attempt(s) ({named})"
    return "already delivered in this run; it waits for its pull request"


def retry_hold_reason(held_until: int | None, look: int) -> str | None:
    """The reason a failed issue waits before its retry, or None once it may be picked."""
    if held_until is None or look >= held_until:
        return None
    return f"held {held_until - look} more look(s) before the retry of a failed attempt"
