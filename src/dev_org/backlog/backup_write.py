"""Write one day's backlog backup, so old issues and pull requests can be looked up (epic #4283).

Epic #4283 asks that every old issue and pull request can be looked up
without GitHub. The backlog backup is a folder of dated files in dev-org's
state folder, one file per backup, each holding a copy of every issue and
pull request it saw. :mod:`dev_org.backlog.lookup` reads the newest file and
finds one entry by its number (issue #4372); this module writes the file that
reader reads. The file's shape is fixed in ``lookup.py``'s docstring
(``dev-org.backlog-backup.v1``), so a writer follows it.

The backlog module never calls a tracker: the caller hands in the entries,
already read, and this module reads and writes the state folder only. The
write is atomic (a temporary file is renamed over the target), so a run that
fails partway never leaves a half-written backup and the copy before it stays
the one a later read finds.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from dev_org.backlog import lookup
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


def path_for(taken: str, directory: Path | None = None) -> Path:
    """The backup file a day ``taken`` is kept in, without writing anything."""
    return (backup_dir() if directory is None else directory) / f"backlog-{taken}.json"


def taken_on(taken: str, directory: Path | None = None) -> bool:
    """Whether a backup for ``taken`` (a ``YYYY-MM-DD`` date) already exists.

    This is the once-a-day gate the loop's backup step reads before it reaches
    a tracker: a day that already has a file needs no fresh copy, so a second
    look the same day reads nothing more from GitHub (criterion 3).
    """
    return path_for(taken, directory).exists()


def write(taken: str, entries: Sequence[dict[str, Any]], directory: Path | None = None) -> Path:
    """Write one day's backup atomically and return the file's path.

    ``taken`` is the day's ``YYYY-MM-DD``; ``entries`` is every issue and pull
    request the backup saw, each in the shape ``lookup.find`` hands back. The
    file is written to a temporary name beside the target and renamed over it,
    so a crash mid-write never leaves a backup a reader would take as whole.
    """
    path = path_for(taken, directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"schema": lookup.SCHEMA, "taken": taken, "entries": list(entries)}
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data), encoding="utf-8")
    temporary.replace(path)
    return path


def backup_dir() -> Path:
    """The folder of dated backups, under the one state folder (GEN-R37)."""
    return forms.state_dir() / lookup.BACKUP_DIRNAME


__all__ = ["backup_dir", "path_for", "taken_on", "write"]
