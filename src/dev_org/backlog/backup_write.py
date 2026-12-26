"""Write one day's backlog backup file, the writer behind the lookup (issue #4373).

Epic #4283 asks that every old issue and pull request can be looked up
without GitHub. ``lookup.py`` reads the newest dated backup file; this module
writes one. It takes the entries and the day as arguments and never reaches
a tracker, so a read stays the adapter's job and this module's only job is a
file ``lookup.find`` can read.

The file is written atomically: the new backup lands under a temporary name
in the same folder and is moved over the dated name only once it is complete,
so a write that fails partway never leaves a broken file and never replaces
the previous day's backup.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.backlog import lookup

if TYPE_CHECKING:
    from pathlib import Path

#: The name a dated backup file is given; ``lookup.FILE_GLOB`` matches it.
FILE_PREFIX = "backlog-"


def backup_path(directory: Path, taken: str) -> Path:
    """The exact file one day's backup is written to."""
    return directory / f"{FILE_PREFIX}{taken}.json"


def already_taken(directory: Path, taken: str) -> bool:
    """Whether a backup for the day ``taken`` is already on disk."""
    return backup_path(directory, taken).exists()


def write_backup(entries: list[dict[str, object]], taken: str, directory: Path) -> Path:
    """Write one day's backup file, atomically, and return its path.

    ``entries`` are the day's issues and pull requests, already shaped as the
    backup keeps them (the shape in ``lookup.py``'s docstring). The file
    carries the schema name and the day, so ``lookup.newest_backup`` and
    ``lookup.find`` read it back unchanged.
    """
    directory.mkdir(parents=True, exist_ok=True)
    data: dict[str, object] = {"schema": lookup.SCHEMA, "taken": taken, "entries": entries}
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    path = backup_path(directory, taken)
    temporary = directory / f".{path.name}.tmp"
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)
    return path


__all__ = ["FILE_PREFIX", "already_taken", "backup_path", "write_backup"]
