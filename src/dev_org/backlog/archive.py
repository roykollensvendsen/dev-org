"""Keep each closed issue and pull request in dev-org's own records, and read them back (issue #4681).

Epic #4283 asks that every old issue and pull request can be looked up
without GitHub. The board read hands this module each issue or pull request
it saw closed; the first time a number is seen it is kept with its title,
body, labels, state and closing date, and never written again. A lookup
answers from these records only and never reaches a tracker. A number that
was never kept is not known: it is never guessed to be open.

The records live in one file, ``backlog-archive.json`` in the state folder::

    {
      "schema": "dev-org.backlog-archive.v1",
      "entries": {
        "4372": {"number": 4372, "kind": "issue", "title": "...", "body": "...",
                 "labels": ["prio:2"], "state": "closed", "state_reason": "COMPLETED",
                 "closed_at": "2026-12-25T10:00:00Z"}
      }
    }
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable
    from pathlib import Path

#: The schema name the records file carries.
SCHEMA = "dev-org.backlog-archive.v1"
#: The records file's name, in the state folder of DEL-R28.
ARCHIVE_FILENAME = "backlog-archive.json"
#: The fields one kept entry holds; any other field the caller hands in is dropped.
FIELDS = ("number", "kind", "title", "body", "labels", "state", "state_reason", "closed_at")


class NotKeptError(LookupError):
    """The number asked for was never kept, so its state is not known."""

    def __init__(self, number: int) -> None:
        """Keep the number asked for, and say plainly that it is not known."""
        self.number = number
        super().__init__(f"#{number} is not known to dev-org's backlog records")


def archive_path() -> Path:
    """The records file, under the one state folder (GEN-R37)."""
    return forms.state_dir() / ARCHIVE_FILENAME


def keep(entries: Iterable[dict[str, Any]], path: Path | None = None) -> list[int]:
    """Keep each entry whose number is not kept yet; return the numbers newly kept.

    An entry already kept is left as it is, so the same close seen on every
    look is written once. A write that fails is swallowed: the records are a
    copy, and the board read that found the close has already succeeded.
    """
    target = archive_path() if path is None else path
    kept = _entries(target)
    new = [_entry(item) for item in entries if str(item.get("number")) not in kept]
    for entry in new:
        kept[str(entry["number"])] = entry
    if new:
        _write(target, kept)
    return [int(entry["number"]) for entry in new]


def find(number: int, path: Path | None = None) -> dict[str, Any]:
    """The kept entry for ``number``; raises :class:`NotKeptError` when it was never kept."""
    entry = _entries(archive_path() if path is None else path).get(str(number))
    if entry is None:
        raise NotKeptError(number)
    return entry


def board_states(numbers: Collection[str], path: Path | None = None) -> dict[str, str]:
    """The board state of each kept number among ``numbers``; a number not kept is left out.

    A merged pull request or an issue closed as done is ``completed``; one
    closed without merging, or as not planned, is ``not_planned``.
    """
    kept = _entries(archive_path() if path is None else path)
    return {number: board_state(kept[number]) for number in numbers if number in kept}


def board_state(entry: dict[str, Any]) -> str:
    """The board state one kept entry means."""
    state = str(entry.get("state") or "").upper()
    if entry.get("kind") == "pull_request":
        return "completed" if state == "MERGED" else "not_planned"
    reason = str(entry.get("state_reason") or "").upper()
    return "not_planned" if reason == "NOT_PLANNED" else "completed"


def _entry(item: dict[str, Any]) -> dict[str, Any]:
    """One entry as the records keep it: the known fields, the number as an integer."""
    entry = {name: item.get(name) for name in FIELDS}
    entry["number"] = int(item["number"])
    entry["labels"] = sorted(str(label) for label in item.get("labels") or [])
    return entry


def _entries(path: Path) -> dict[str, dict[str, Any]]:
    """Every kept entry by its number as text; none when the file is missing or unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return {}
    entries = data.get("entries")
    return {str(k): v for k, v in entries.items() if isinstance(v, dict)} if isinstance(entries, dict) else {}


def _write(path: Path, entries: dict[str, dict[str, Any]]) -> None:
    """Write the records whole through a temporary file, best effort."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps({"schema": SCHEMA, "entries": entries}), encoding="utf-8")
        temporary.replace(path)
    except OSError:
        return


__all__ = [
    "ARCHIVE_FILENAME",
    "SCHEMA",
    "NotKeptError",
    "archive_path",
    "board_state",
    "board_states",
    "find",
    "keep",
]
