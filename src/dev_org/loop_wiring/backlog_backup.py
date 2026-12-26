"""The loop's backlog-backup step: keep one dated copy of every issue and PR each day (epic #4283).

Epic #4283 asks that every old issue and pull request can be looked up
without GitHub. The backlog module writes and reads the dated backup files
but never calls a tracker (``dev_org.backlog.backup_write``), and the GitHub
adapter reads the entries (``dev_org.gateway.github``); this seam joins the
two (ADR-DEV-012): it opens the concrete adapter, reads every entry, and asks
the writer to save one file for the day. The step is taken at most once a day:
a second look the same day finds the day's file already there and reads
nothing more from GitHub, and the first look of a new day writes a new file.
Best-effort: a missing App credential is a skip, a failed read or write is
written to the trace as ``backlog.backup_failed``, and neither stops or slows
the look. A read that fails partway leaves no new file (the write is atomic
and only happens after every entry is read).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from dev_org import hub_repo, settings
from dev_org.backlog import backup_write
from dev_org.gateway.github import GitHubAdapter

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: The event written when a backup is taken; its payload names the day and count.
BACKUP_EVENT = "backlog.backup"
#: The event written when a backup cannot be taken; its payload names the reason.
FAILED_EVENT = "backlog.backup_failed"


def backup_step(
    on_event: Callable[[str, dict[str, object]], None] | None = None,
    *,
    repo: str | None = None,
    clock: Callable[[], datetime] | None = None,
    read: Callable[[str], list[dict[str, Any]]] | None = None,
    directory: Path | None = None,
) -> Callable[[], str]:
    """The loop's backup step: take one dated copy for the day, at most once.

    Each call looks for the day's file first; a day already backed up is left
    alone and reads nothing from GitHub (criterion 3), and a new day's first
    call reads every issue and pull request and writes one file. Returns a
    one-line human reason for what it did. ``repo`` defaults to the hub's one
    project (``hub_repo``); ``clock``, ``read`` and ``directory`` are test
    seams (the day's date, the tracker read, and the backups folder).
    """
    repo = repo or hub_repo.hub_repository()
    on_event = on_event or _no_event
    clock = clock or (lambda: datetime.now(UTC))
    read = read or _read_backlog

    def step() -> str:
        today = clock().date().isoformat()
        if backup_write.taken_on(today, directory):
            return "backlog backup already taken today"
        try:
            entries = read(repo)
        except _SkippedError as error:
            # No App credential is a skip, never a failure: nothing went wrong
            # with a tracker read, so no ``backlog.backup_failed`` is written.
            return f"backlog backup skipped: {error}"
        except Exception as error:  # noqa: BLE001 - a failed read writes to the trace, never stops the look
            on_event(FAILED_EVENT, {"error": str(error)})
            return f"backlog backup failed: {error}"
        try:
            backup_write.write(today, entries, directory)
        except Exception as error:  # noqa: BLE001 - a failed write writes to the trace, never stops the look
            on_event(FAILED_EVENT, {"error": str(error)})
            return f"backlog backup failed: {error}"
        on_event(BACKUP_EVENT, {"taken": today, "entries": len(entries)})
        return f"backlog backup taken for {today} ({len(entries)} entries)"

    return step


class _SkippedError(RuntimeError):
    """The backup is skipped, not failed: no App credential is set."""


def _read_backlog(repo: str) -> list[dict[str, Any]]:
    """Read every issue and pull request of ``repo`` through the GitHub adapter.

    The concrete adapter is chosen here (ADR-DEV-012). A missing App
    credential is a concrete skip, never a guessed-empty backup: it raises
    :class:`_SkippedError`, so the step returns a skip without a failure event
    and leaves the previous copy.
    """
    app_id = settings.read_key("GITHUB_APP_ID")
    if not app_id or not settings.PEM_FILE.exists():
        msg = "the GitHub App id or key is missing"
        raise _SkippedError(msg)
    adapter = GitHubAdapter(app_id=int(app_id), private_key_path=settings.PEM_FILE, repo=repo)
    return adapter.backlog_entries()


def _no_event(_kind: str, _payload: dict[str, object]) -> None:
    """The default event sink for a caller that hands in none."""


__all__ = ["BACKUP_EVENT", "FAILED_EVENT", "backup_step"]
