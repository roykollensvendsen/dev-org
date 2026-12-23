"""When a conflicted PR handed back to its engine is picked again (issue #3414).

On 23 December PRs #3359 and #3362 sat in conflict for two hours. The merge
pass said they were handed to their engine earlier on the same head, and the
loop skipped their issues because each already had an open PR. Each side
waited for the other. This module holds the one rule both sides now share: a
conflicted PR handed back with no new commit for :data:`REBASE_WAIT` is
picked again for its issue, to rebase and resolve.
"""

from __future__ import annotations

from datetime import datetime, timedelta

#: How long a handed-back conflicted PR may go without a new commit before its issue is picked again.
REBASE_WAIT = timedelta(minutes=20)


def rebase_due(handed: float, now: float) -> bool:
    """Whether a PR handed back at ``handed`` (seconds) is due to be picked again at ``now``."""
    return now - handed >= REBASE_WAIT.total_seconds()


def waits_for_rebase(handed: datetime | None) -> str:
    """The merge pass's words for such a PR: it waits for a rebase, picked at a named time."""
    if handed is None:
        return f"waits for a rebase, picked within {int(REBASE_WAIT.total_seconds() // 60)} minutes"
    return f"waits for a rebase, picked at {(handed + REBASE_WAIT).strftime('%H:%M')} UTC"


__all__ = ["REBASE_WAIT", "rebase_due", "waits_for_rebase"]
