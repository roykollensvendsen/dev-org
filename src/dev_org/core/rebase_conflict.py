"""How a rebase conflict before the push ends an attempt (DEL-R25).

dev-org never resolves a conflict itself: it undoes its rebase and ends the
attempt ``FAILED`` with the reason ``conflict``. The message names the files
that conflicted, so the next attempt can be told where to look.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The reason code a conflicted attempt ends with.
CONFLICT_REASON = "conflict"


def conflicting_files(lines: str | Iterable[str]) -> tuple[str, ...]:
    """The files git lists as unmerged, in order, without blanks or repeats."""
    rows = lines.splitlines() if isinstance(lines, str) else lines
    return tuple(dict.fromkeys(row.strip() for row in rows if row.strip()))


def conflict_message(branch: str, detail: str, files: Iterable[str]) -> str:
    """The line that ends a conflicted attempt, naming the conflicting files."""
    named = ", ".join(files) or "unknown files"
    return (
        f"rebase of {branch} onto main conflicted in {named}; "
        f"the rebase was undone, not force-resolved: {detail}"
    )
