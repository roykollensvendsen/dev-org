"""Write one dated backlog backup file, the file ``lookup`` reads (issue #4566).

The shape is the one in ``lookup.py``'s docstring (``dev-org.backlog-backup.v1``).
The file is written to a temporary name and moved into place, so a write that
fails never leaves a half file and never touches an earlier backup. This
module reads no tracker: the caller hands in the entries.

Each backup is kept for :data:`KEPT_DAYS` days (LOG-R29): every write then
removes the backups taken longer ago than that, and keeps every younger one,
so old files never pile up.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from dev_org.foundation.archive.backlog import lookup

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

#: How many days each backup is kept before a backup pass removes it (LOG-R29).
KEPT_DAYS = 7


def backup_path(day: date, directory: Path | None = None) -> Path:
    """Where the backup taken on ``day`` is kept."""
    return (directory or lookup.backup_dir()) / f"backlog-{day.isoformat()}.json"


def taken_on(day: date, directory: Path | None = None) -> bool:
    """Whether a backup for ``day`` is already on disk."""
    return backup_path(day, directory).is_file()


def write_backup(entries: Sequence[dict[str, Any]], day: date, directory: Path | None = None) -> Path:
    """Save ``entries`` as the backup of ``day`` and return the file's path."""
    path = backup_path(day, directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    document = {"schema": lookup.SCHEMA, "taken": day.isoformat(), "entries": list(entries)}
    scratch = path.with_suffix(".json.part")
    scratch.write_text(json.dumps(document, indent=1, sort_keys=True), encoding="utf-8")
    scratch.replace(path)
    remove_expired(day, directory)
    return path


def remove_expired(today: date, directory: Path | None = None) -> list[Path]:
    """Remove each backup taken more than :data:`KEPT_DAYS` days before ``today``.

    A backup exactly :data:`KEPT_DAYS` days old, or younger, is kept, and a
    file whose name holds no date is left alone. Returns the removed paths.
    """
    cutoff = today - timedelta(days=KEPT_DAYS)
    folder = directory or lookup.backup_dir()
    expired = [path for path in sorted(folder.glob(lookup.FILE_GLOB)) if _taken_before(path, cutoff)]
    for path in expired:
        path.unlink(missing_ok=True)
    return expired


def _taken_before(path: Path, cutoff: date) -> bool:
    """Whether the backup at ``path`` was taken before ``cutoff``, by its name."""
    try:
        taken = date.fromisoformat(path.stem.removeprefix("backlog-"))
    except ValueError:
        return False
    return taken < cutoff
