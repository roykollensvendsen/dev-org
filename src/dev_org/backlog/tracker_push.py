"""Keep a task change in dev-org's own store before the tracker hears of it (issue #4397).

Epic #4283 makes dev-org's store the place where tasks live, with the tracker
(GitHub today) only showing them. So a change dev-org makes to a task, its
state, its labels or its dependencies, is written to the store first, and only
then pushed to the tracker. A push that fails stays in the store as pending,
and :func:`push_pending` tries it again on the next look until the tracker
shows the stored state. Each try is written to the trace through the
``record`` callable the caller hands in.

This module never knows which tracker it talks to: the caller hands in an
object with ``read_task`` and ``write_task`` (:class:`Tracker`). The store is
one file, ``task-changes.json`` in the state folder, shaped::

    {
      "schema": "dev-org.task-changes.v1",
      "changes": [
        {"number": 4397, "fields": {"state": "closed", "labels": ["a"]},
         "pushed": false, "tries": 1}
      ]
    }

``fields`` holds only what the change set; the keys are ``state``,
``labels`` and ``depends_on``.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Protocol

from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: The schema name the store file carries.
SCHEMA = "dev-org.task-changes.v1"
#: The store file's name in the state folder.
STORE_NAME = "task-changes.json"
#: The fields a change may set.
FIELDS = ("state", "labels", "depends_on")

type Record = Callable[[str, dict[str, object]], None]


class Tracker(Protocol):
    """What the push needs from a tracker: read one task, and write its fields."""

    def read_task(self, number: int) -> dict[str, Any]:
        """The task's current ``state``, ``labels`` and ``depends_on`` on the tracker."""
        ...

    def write_task(self, number: int, fields: dict[str, Any]) -> None:
        """Set the given fields of one task on the tracker; raise when it fails."""
        ...


def store_path() -> Path:
    """The store file, under the one state folder (GEN-R37)."""
    return forms.state_dir() / STORE_NAME


def load(path: Path | None = None) -> list[dict[str, Any]]:
    """Every stored change, oldest first; an unreadable file holds none."""
    target = store_path() if path is None else path
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return []
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return []
    return [item for item in data.get("changes") or [] if isinstance(item, dict)]


def _save(changes: list[dict[str, Any]], path: Path | None) -> None:
    """Write the store whole, through a side file so a crash never leaves half of it."""
    target = store_path() if path is None else path
    target.parent.mkdir(parents=True, exist_ok=True)
    side = target.with_suffix(".tmp")
    side.write_text(json.dumps({"schema": SCHEMA, "changes": changes}, indent=2), encoding="utf-8")
    side.replace(target)


def _normal(fields: dict[str, Any]) -> dict[str, Any]:
    """The fields a change may set, with lists kept sorted so they compare as sets."""
    kept = {key: value for key, value in fields.items() if key in FIELDS}
    for key in ("labels", "depends_on"):
        if key in kept:
            kept[key] = sorted(kept[key])
    return kept


def store_change(number: int, fields: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    """Keep one task change in the store as pending, merged into any older pending one."""
    changes = load(path)
    entry = next((item for item in changes if item.get("number") == number), None)
    if entry is None:
        entry = {"number": number, "fields": {}, "pushed": False, "tries": 0}
        changes.append(entry)
    entry["fields"] = {**entry.get("fields", {}), **_normal(fields)}
    entry["pushed"] = False
    _save(changes, path)
    return entry


def change_task(
    number: int, fields: dict[str, Any], tracker: Tracker, record: Record, path: Path | None = None
) -> bool:
    """Store a task change first, then push it; whether the tracker now shows it."""
    store_change(number, fields, path)
    return push_pending(tracker, record, path) == 0


def shows(tracker: Tracker, number: int, fields: dict[str, Any]) -> bool:
    """Whether the tracker holds every stored field of the task that it keeps at all."""
    current = _normal(tracker.read_task(number))
    return all(current[key] == value for key, value in fields.items() if key in current)


def _push_one(entry: dict[str, Any], tracker: Tracker, record: Record) -> None:
    """Try one pending change once, and write the try to the trace."""
    number, fields = int(entry["number"]), dict(entry.get("fields", {}))
    entry["tries"] = int(entry.get("tries", 0)) + 1
    facts: dict[str, object] = {"number": number, "fields": fields, "try": entry["tries"]}
    try:
        tracker.write_task(number, fields)
        entry["pushed"] = shows(tracker, number, fields)
    except (OSError, RuntimeError, TypeError, ValueError) as error:  # the change stays pending, never lost
        record("task_push_failed", {**facts, "error": str(error)})
        return
    record("task_pushed" if entry["pushed"] else "task_push_unseen", facts)


def push_pending(tracker: Tracker, record: Record, path: Path | None = None) -> int:
    """Push every pending change once; how many are still pending afterwards."""
    changes = load(path)
    pending = [entry for entry in changes if not entry.get("pushed")]
    for entry in pending:
        _push_one(entry, tracker, record)
    if pending:
        _save(changes, path)
    return sum(1 for entry in changes if not entry.get("pushed"))


__all__ = [
    "SCHEMA",
    "STORE_NAME",
    "Tracker",
    "change_task",
    "load",
    "push_pending",
    "shows",
    "store_change",
    "store_path",
]
