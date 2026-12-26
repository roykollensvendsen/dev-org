"""The loop's daily backlog backup: read from GitHub, write one file a day (issue #4373).

Epic #4283 asks that every old issue and pull request can be looked up
without GitHub. The GitHub adapter copies the repository's issues and pull
requests (``backlog_copy``); this module joins that read to the pure writer
(``dev_org.backlog.backup_write``) and guards it to at most one file a day:
once a day's backup is on disk, a later look the same day reads nothing more
from GitHub, and the first look of the next day writes the new file.

The join is best-effort and never stops the loop: a read that fails partway
writes no file, leaves the previous backup in place, and says so on the
trace. The read, the day and the folder are injected so a test stands in for
GitHub and the clock; the wiring's caller (the loop's startup reconcile)
chooses the real adapter.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from dev_org import settings
from dev_org.backlog import backup_write, lookup
from dev_org.gateway.github import GitHubAdapter

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    #: Reads the day's issues and pull requests, shaped for the backup.
    Reader = Callable[[], list[dict[str, Any]]]
    #: Names the day the backup is for, as ``YYYY-MM-DD``.
    Day = Callable[[], str]
    #: The loop's event sink: an event type and its payload.
    Sink = Callable[[str, dict[str, object]], None]


def loop_backlog_backup(
    repo: str,
    on_event: Sink | None = None,
    *,
    read: Reader | None = None,
    taken: Day | None = None,
    directory: Path | None = None,
) -> Callable[[], str]:
    """The loop's daily backlog backup step, returning a one-line reason.

    Each call reads GitHub and writes a backup file only when no backup for
    the day exists yet; a day already backed up is a no-op that never reaches
    GitHub. A read failure writes no file, leaves the previous backup in
    place and, when a sink is given, journals ``backlog.backup_failed``.
    The real read opens the GitHub adapter; a test injects its own.
    """

    def read_now() -> list[dict[str, Any]]:
        app_id = settings.read_key("GITHUB_APP_ID")
        if not app_id or not settings.PEM_FILE.exists():
            msg = "the GitHub App id or key is missing"
            raise RuntimeError(msg)
        adapter = GitHubAdapter(app_id=int(app_id), private_key_path=settings.PEM_FILE, repo=repo)
        return adapter.backlog_entries()

    def day_now() -> str:
        return datetime.now(UTC).strftime("%Y-%m-%d")

    reader = read if read is not None else read_now
    today = taken if taken is not None else day_now
    folder = lookup.backup_dir() if directory is None else directory

    def step() -> str:
        day = today()
        if backup_write.already_taken(folder, day):
            return f"backlog backup skipped: already taken for {day}"
        try:
            entries = reader()
        except Exception as error:  # noqa: BLE001 - a failed read must not stop the loop
            if on_event is not None:
                on_event("backlog.backup_failed", {"taken": day, "error": str(error)})
            return f"backlog backup failed: {error}"
        path = backup_write.write_backup(entries, day, folder)
        if on_event is not None:
            on_event("backlog.backup_taken", {"taken": day, "path": str(path), "entries": len(entries)})
        return f"backlog backup written for {day}"

    return step


__all__ = ["loop_backlog_backup"]
