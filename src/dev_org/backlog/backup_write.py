"""Write one dated backlog backup file, the file ``lookup`` reads (issue #4566).

The shape is the one in ``lookup.py``'s docstring (``dev-org.backlog-backup.v1``).
The file is written to a temporary name and moved into place, so a write that
fails never leaves a half file and never touches an earlier backup. This
module reads no tracker: the caller hands in the entries.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from dev_org.backlog import lookup

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import date
    from pathlib import Path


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
    return path
