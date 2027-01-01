"""How a rebase that conflicts ends its attempt (DEL-R2, DEL-R25).

dev-org never resolves a conflict itself. It undoes its own rebase, so the
branch and the working copy are as they were, and ends the attempt
``FAILED`` ``conflict``. When a pull request is already open it first
writes ``merge blocked`` on it. The conflicting files are returned, so the
next attempt's brief can name them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: The note written on an open pull request before the attempt ends.
MERGE_BLOCKED = "merge blocked"


@dataclass(frozen=True)
class ConflictEnd:
    """A conflicted attempt's end: outcome, reason, files, and notes written."""

    outcome: str
    reason: str
    files: tuple[str, ...]
    notes: tuple[str, ...]


def conflicting_files(git: Callable[..., str]) -> tuple[str, ...]:
    """The files the stopped rebase left unmerged."""
    out = git("diff", "--name-only", "--diff-filter=U")
    return tuple(line.strip() for line in out.splitlines() if line.strip())


def end_on_conflict(
    git: Callable[..., str],
    *,
    pr_open: bool,
    write_note: Callable[[str], None],
) -> ConflictEnd:
    """Undo the rebase and end the attempt ``FAILED`` ``conflict``."""
    files = conflicting_files(git)
    git("rebase", "--abort")
    notes: tuple[str, ...] = ()
    if pr_open:
        write_note(MERGE_BLOCKED)
        notes = (MERGE_BLOCKED,)
    return ConflictEnd("FAILED", "conflict", files, notes)


__all__ = ["MERGE_BLOCKED", "ConflictEnd", "conflicting_files", "end_on_conflict"]
