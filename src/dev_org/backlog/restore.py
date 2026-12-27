"""Bring one backlog backup back into an empty store (issue #5126, epic #4283).

The store is about to become the only full copy of the backlog
(docs/design/own-backlog.md, gaps), so the backup ``backup_write`` takes each
day must be readable back into an empty dev-org. This module reads one
``dev-org.backlog-backup.v1`` file, the shape ``lookup.py``'s docstring
describes, and saves every issue entry as a stored backlog task with its
number, title, text, state and labels. Pull request entries are not tasks
and are passed over.

The whole file is read and checked before the store is touched: a file that
cannot be parsed, of another schema, or with an issue entry that cannot
become a task, raises :class:`UnreadableBackupError` naming the file, and a
store that already holds a task raises ``export.NotEmptyError``. Either way
the store is left as it was. It reads no tracker.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from dev_org.backlog import export, fill, lookup
from dev_org.state.models import BacklogTask

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.state.store import BacklogStore

#: Who a restored task's change row is attributed to.
RESTORE_BY = "restore"


class UnreadableBackupError(ValueError):
    """The backup file cannot be parsed, is of another schema, or holds a broken issue entry."""


def restore_file(path: Path, store: BacklogStore, *, by: str = RESTORE_BY, at: datetime | None = None) -> int:
    """Save every issue entry of the backup at ``path`` into an empty store; return how many.

    Raises :class:`UnreadableBackupError` or ``export.NotEmptyError`` before
    anything is saved, so a refused file leaves the store unchanged.
    """
    tasks = backup_tasks(path)
    if store.all_backlog_tasks() or store.backlog_changes():
        raise export.NotEmptyError
    moment = at or datetime.now(UTC)
    for task in tasks:
        store.save_backlog_task(task, by=by, at=moment)
    return len(tasks)


def backup_tasks(path: Path) -> list[BacklogTask]:
    """The stored task each issue entry of the backup at ``path`` becomes."""
    entries = _read_entries(path)
    try:
        return [task_for_entry(entry) for entry in entries if entry.get("kind") == "issue"]
    except (KeyError, TypeError, ValueError) as error:
        message = f"{path} holds an issue entry that cannot be restored: {str(error).splitlines()[0]}"
        raise UnreadableBackupError(message) from None


def task_for_entry(entry: dict[str, Any]) -> BacklogTask:
    """The stored task one issue entry becomes, keyed ``t-GH-<number>`` like the fill's."""
    number = int(entry["number"])
    labels = [str(label) for label in entry.get("labels") or []]
    return BacklogTask(
        id=f"t-GH-{number}",
        title=str(entry["title"]),
        text=str(entry.get("body") or ""),
        priority=fill.priority_of(labels),
        status=str(entry.get("state") or "open"),
        labels=labels,
        author=fill.AUTHOR,
        tracker_numbers={fill.TRACKER: number},
    )


def _read_entries(path: Path) -> list[dict[str, Any]]:
    """The entries of the backup at ``path``, or ``UnreadableBackupError`` naming the file."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        message = f"{path} cannot be read as a backlog backup: {error}"
        raise UnreadableBackupError(message) from None
    schema = document.get("schema") if isinstance(document, dict) else None
    if schema != lookup.SCHEMA:
        message = f"{path} is not a {lookup.SCHEMA} backup (schema {schema!r})"
        raise UnreadableBackupError(message)
    return [entry for entry in document.get("entries") or [] if isinstance(entry, dict)]


__all__ = ["RESTORE_BY", "UnreadableBackupError", "backup_tasks", "restore_file", "task_for_entry"]
