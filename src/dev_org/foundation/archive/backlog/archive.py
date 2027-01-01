"""Keep each closed issue and pull request in dev-org's own records (issue #4681).

Epic #4283 asks that every old issue and pull request can be looked up
without GitHub. A closed issue used to live only on GitHub, so a lookup
failed whenever GitHub could not be read. This module keeps one record file
per closed issue or merged or closed pull request, written once, and reads
it back from disk. It also notes which numbers the last complete board read
saw open, so the board read can tell which ones have closed since.

One record, ``backlog-archive/<number>.json``, has the backup entry's shape
of :mod:`dev_org.foundation.archive.backlog.lookup`: ``number``, ``kind`` (``issue`` or
``pull_request``), ``title``, ``body``, ``labels``, ``state`` and
``closed_at``, and ``close_reason`` when the closer gave one. Nothing here calls a tracker.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Collection
    from pathlib import Path

#: The folder, in the state folder of DEL-R28, that holds one record per closed task.
ARCHIVE_DIRNAME = "backlog-archive"
#: The file, inside that folder, naming the numbers the last complete read saw open.
OPEN_FILENAME = "open-numbers.json"
#: The fields every kept record carries.
FIELDS = ("number", "kind", "title", "body", "labels", "state", "closed_at")
#: Fields a record carries only when the closer gave them (issue #5003).
OPTIONAL_FIELDS = ("close_reason", "head_commit", "closes")


def archive_dir() -> Path:
    """The folder of kept records, under the one state folder (GEN-R37)."""
    return forms.state_dir() / ARCHIVE_DIRNAME


def keep(entry: dict[str, Any], directory: Path | None = None) -> bool:
    """Keep one closed issue or pull request once; True when it was newly kept.

    A record already kept is left as it is, so a second sight adds nothing.
    An entry without a number, or whose state is open, is never kept.
    """
    if not isinstance(entry.get("number"), int) or str(entry.get("state", "")).lower() == "open":
        return False
    path = _path(entry["number"], directory)
    if path.exists():
        return False
    record = {name: entry.get(name) for name in FIELDS}
    record.update({name: entry[name] for name in OPTIONAL_FIELDS if name in entry})
    _write(path, record)
    return True


def find_kept(number: int, directory: Path | None = None) -> dict[str, Any] | None:
    """The kept record of ``number``, or None when it was never kept.

    None means "not known"; a caller must never read it as open.
    """
    try:
        data = json.loads(_path(number, directory).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    return data if isinstance(data, dict) and data.get("number") == number else None


def left_open(open_now: Collection[int], directory: Path | None = None) -> list[int]:
    """The numbers noted open at the last complete read that are not open now.

    The numbers seen now are noted for the next read. An empty ``open_now``
    notes nothing and returns nothing, since an empty answer is more likely
    a fault than a board with nothing open.
    """
    if not open_now:
        return []
    path = _folder(directory) / OPEN_FILENAME
    try:
        before = {int(number) for number in json.loads(path.read_text(encoding="utf-8"))}
    except OSError, ValueError, TypeError:
        before = set()
    _write(path, sorted(open_now))
    return sorted(before - set(open_now))


def _folder(directory: Path | None) -> Path:
    """The records folder asked for, or the one in the state folder."""
    return archive_dir() if directory is None else directory


def _path(number: int, directory: Path | None) -> Path:
    """The file one number's record lives in."""
    return _folder(directory) / f"{number}.json"


def _write(path: Path, data: object) -> None:
    """Write ``data`` as JSON in one step, so a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


__all__ = ["ARCHIVE_DIRNAME", "FIELDS", "archive_dir", "find_kept", "keep", "left_open"]
