"""Take the backlog backup at most once a day, from the merge pass (issue #4566).

The merge pass already holds the GitHub adapter, so each pass hands it here.
On a day that already has a backup nothing is read; otherwise every issue and
pull request is read and saved. A failed read leaves the earlier backup as it
was and writes ``backlog.backup_failed`` to the trace.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, Protocol

from dev_org.foundation.archive.backlog import backup_write

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


#: What a GitHub read or the disk raises: an HTTP error (RuntimeError), a
#: wrong answer shape (TypeError, ValueError), or a network or disk failure (OSError).
_READ_FAILURES = (RuntimeError, TypeError, ValueError, OSError)


class EntrySource(Protocol):
    """What the backup reads: the GitHub adapter, or a stand-in."""

    def backlog_entries(self) -> list[dict[str, Any]]:
        """Every issue and pull request as a backup entry."""
        ...


def _today() -> date:
    return datetime.now(UTC).date()


def take_daily_backup(
    source: EntrySource,
    on_event: Callable[[str, dict[str, object]], None],
    *,
    today: Callable[[], date] = _today,
    directory: Path | None = None,
) -> Path | None:
    """Save today's backup unless one exists; the new file's path, or None."""
    day = today()
    if backup_write.taken_on(day, directory):
        return None
    try:
        path = backup_write.write_backup(source.backlog_entries(), day, directory)
    except _READ_FAILURES as error:
        on_event("backlog.backup_failed", {"error": str(error)})
        return None
    on_event("backlog.backup_taken", {"path": str(path)})
    return path
