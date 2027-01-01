"""Find one old issue or pull request in the backlog backup, without GitHub (issue #4372).

Epic #4283 asks that every old issue and pull request can be looked up
without GitHub. The backlog backup is a folder of dated files in dev-org's
state folder, one file per backup, each holding a copy of every issue and
pull request it saw. This module reads the newest file and finds one entry
by its number. It reads the disk only and never reaches a tracker.

One backup file, ``backlog-backups/backlog-<YYYY-MM-DD>.json``, holds::

    {
      "schema": "dev-org.backlog-backup.v1",
      "taken": "2026-12-25",
      "entries": [
        {"number": 4372, "kind": "issue", "title": "...", "state": "open", ...},
        {"number": 4361, "kind": "pull_request", "title": "...", ...}
      ]
    }

An entry may carry ``url``, its own address, and ``links``, the tasks it
names (issue #4377); :func:`describe` prints both when they are there.

``number`` and ``kind`` are the only fields the reader needs; every other
field is the entry's own, and :func:`find` hands it back unchanged, so the
command's ``--json`` prints the entry in exactly the shape the backup keeps.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from dev_org.foundation.archive.backlog import archive
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from pathlib import Path

#: The schema name every backup file carries.
SCHEMA = "dev-org.backlog-backup.v1"
#: The folder, in the state folder of DEL-R28, that holds the dated backups.
BACKUP_DIRNAME = "backlog-backups"
#: The name each dated backup file has; the date sorts the files by age.
FILE_GLOB = "backlog-*.json"
#: What each kind of entry is called when it is printed for a person.
KIND_NAMES = {"issue": "issue", "pull_request": "pull request"}


@dataclass(frozen=True)
class Backup:
    """One backup file: the day it was taken and the entries it holds."""

    taken: str
    path: Path
    entries: list[dict[str, Any]] = field(default_factory=list)


class NotInBackupError(LookupError):
    """The number asked for is not in the newest backup, or there is none.

    ``taken`` is the date of the newest backup, or ``None`` when there is no
    backup at all, so the message can say how old the copy that lacked it is.
    """

    def __init__(self, number: int, taken: str | None) -> None:
        """Keep the number asked for and the newest backup's date."""
        self.number = number
        self.taken = taken
        where = f"the newest backup, from {taken}" if taken else "no backup, because none has been taken yet"
        super().__init__(f"#{number} is not in {where}")


def backup_dir() -> Path:
    """The folder of dated backups, under the one state folder (GEN-R37)."""
    return forms.state_dir() / BACKUP_DIRNAME


def newest_backup(directory: Path | None = None) -> Backup | None:
    """The newest readable backup in ``directory``, or ``None`` when there is none.

    A file that cannot be read, or that is not a backup, is passed over for
    the next newest, so one broken file does not hide the copy before it.
    """
    folder = backup_dir() if directory is None else directory
    for path in sorted(folder.glob(FILE_GLOB), reverse=True):
        backup = _read(path)
        if backup is not None:
            return backup
    return None


def find(number: int, directory: Path | None = None) -> tuple[dict[str, Any], Backup]:
    """The entry with ``number`` in the newest backup, and that backup.

    A number the backup lacks is looked for in the records of closed tasks
    (issue #4681). Raises :class:`NotInBackupError` when neither holds it.
    """
    backup = newest_backup(directory)
    entry = _entry_in(backup, number)
    if entry is not None and backup is not None:
        return entry, backup
    kept = archive.find_kept(number)
    if kept is not None:
        return kept, Backup(taken=f"closed tasks, closed {kept.get('closed_at')}", path=archive.archive_dir())
    raise NotInBackupError(number, backup.taken if backup else None)


def _entry_in(backup: Backup | None, number: int) -> dict[str, Any] | None:
    """The entry with ``number`` in ``backup``, or None."""
    entries = backup.entries if backup else []
    return next((entry for entry in entries if entry.get("number") == number), None)


def kind_name(entry: dict[str, Any]) -> str:
    """Whether the entry is an issue or a pull request, in plain words."""
    return KIND_NAMES.get(str(entry.get("kind", "")), "entry of unknown kind")


def describe(entry: dict[str, Any], backup: Backup) -> list[str]:
    """The lines that show one entry to a person, naming what it is and where from."""
    head = f"{kind_name(entry).capitalize()} #{entry.get('number')}: {entry.get('title', '')}".rstrip()
    lines = [
        head,
        f"State: {entry.get('state', 'unknown')}",
        f"From the backup of {backup.taken}, not from GitHub.",
    ]
    links = link_lines(entry)
    if links:
        lines += ["Links:", *(f"  {link}" for link in links)]
    body = str(entry.get("body") or "").strip()
    if body:
        lines += ["", body]
    return lines


def link_lines(entry: dict[str, Any]) -> list[str]:
    """The entry's own address and the tasks it links to, one line each.

    ``url`` is the entry's address on the tracker; ``links`` is a list whose
    items are either a plain address or ``{"relation": ..., "number": ...}``,
    printed as ``closes #4372``.
    """
    own = [str(entry["url"])] if entry.get("url") else []
    return own + [_link_line(link) for link in entry.get("links") or []]


def _link_line(link: object) -> str:
    """One link as a person reads it: a relation and a number, or the address itself."""
    if not isinstance(link, dict):
        return str(link)
    relation = str(link.get("relation") or "links to")
    return f"{relation} #{link.get('number')}"


def _read(path: Path) -> Backup | None:
    """One backup file, or ``None`` when it cannot be read or is not a backup."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return None
    entries = [item for item in data.get("entries") or [] if isinstance(item, dict)]
    taken = str(data.get("taken") or path.stem.removeprefix("backlog-"))
    return Backup(taken=taken, path=path, entries=entries)


__all__ = [
    "BACKUP_DIRNAME",
    "SCHEMA",
    "Backup",
    "NotInBackupError",
    "backup_dir",
    "describe",
    "find",
    "kind_name",
    "link_lines",
    "newest_backup",
]
