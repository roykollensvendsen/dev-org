"""Export and import the whole backlog graph as one versioned document (epic #4283).

Epic #4283 asks that every task can be exported and imported into an empty
dev-org, so the backlog survives the loss of a tracker or a machine
(docs/design/own-backlog.md, step 7). This module writes every task in the
stored backlog, with its dependencies and state, and every kept change to
them, to one JSON document in the versioned format ``dev-org.work.v2``. It
imports the tasks of such a document back into an empty store; the changes
are not read back yet, and a file without them is still imported.

The import refuses a store that is not empty and changes nothing then, so a
document is never written over the tasks a live dev-org already holds. It
reads no tracker. ``export`` and ``import_backlog`` work on the document in
memory; ``write_export`` and ``import_file`` keep it as one JSON file at a
path the caller chooses, and read it back in exactly the shape it was written.
``dev-org backlog import --file <path>`` reads such a file into the store of
the dev-org it runs in (issue #4744).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from dev_org.foundation.state.models import BacklogTask

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.foundation.state.store import BacklogStore

#: The versioned format an export carries (docs/design/own-backlog.md). It
#: adds to today's ``dev-org.work.v1`` what that lacks: the dependencies and
#: the state of every stored task, closed ones too, and the tasks' history.
SCHEMA = "dev-org.work.v2"
#: The author a task imported back is attributed to, since the import saves
#: each task as it stands rather than rewriting the original change rows.
IMPORT_BY = "import"


class UnreadableExportError(ValueError):
    """The export file cannot be read, or is not in a format this module knows."""


class NotEmptyError(ValueError):
    """The store already holds a task or a change row; an import refuses it."""

    def __init__(self) -> None:
        """Name the empty-store rule the import refused."""
        message = "import refused: the store already holds a task or a change row"
        super().__init__(message)


def export(store: BacklogStore) -> dict[str, Any]:
    """Every task in the backlog graph, and every change to one, as one document.

    The document carries the versioned schema, when it was taken, and the whole
    tasks (each with its ``dependencies`` and ``status``), so it is a copy to
    keep and a move to another dev-org. ``changes`` holds every kept change in
    stored order: its task, the fields it set, who made it and when. The
    document holds those four fields only, the layout
    ``src/dev_org/adapters/gateway/tests/test_work_export_v2.py`` pins.
    """
    return {
        "schema": SCHEMA,
        "exported_at": datetime.now(UTC).isoformat(),
        "tasks": [task.model_dump(mode="json") for task in store.all_backlog_tasks()],
        "changes": [change.model_dump(mode="json") for change in store.backlog_changes()],
    }


def import_backlog(
    document: dict[str, Any],
    store: BacklogStore,
    *,
    by: str = IMPORT_BY,
    at: datetime | None = None,
) -> list[str]:
    """Import ``document`` into an empty store; return the imported tasks' IDs.

    Refuses, changing nothing, when the store already holds a task or a change
    row (criterion 2): a document is only ever read into an empty dev-org. Each
    task is saved as it stands, restoring the graph with its dependencies.
    """
    _check_schema(document.get("schema"))
    tasks = _tasks(document)
    if store.all_backlog_tasks() or store.backlog_changes():
        raise NotEmptyError
    moment = at or datetime.now(UTC)
    for task in tasks:
        store.save_backlog_task(task, by=by, at=moment)
    return [task.id for task in tasks]


def write_export(store: BacklogStore, path: Path) -> Path:
    """Write the whole backlog graph to the one JSON file at ``path``; return it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(export(store), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def import_file(path: Path, store: BacklogStore, *, by: str = IMPORT_BY) -> list[str]:
    """Import the export file at ``path`` into an empty store; return the IDs.

    The whole file is read and checked before the store is asked anything, so
    a file that cannot be read, or of an unknown schema, raises
    ``UnreadableExportError`` and leaves the store untouched.
    """
    return import_backlog(read_export(path), store, by=by)


def read_export(path: Path) -> dict[str, Any]:
    """The JSON document at ``path``, or ``UnreadableExportError`` saying in one line why not."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        message = f"{path} cannot be read: {error}"
        raise UnreadableExportError(message) from None
    if not isinstance(document, dict):
        message = f"{path} is not an export document"
        raise UnreadableExportError(message)
    return document


def check_document(document: dict[str, Any]) -> None:
    """Refuse, with ``UnreadableExportError``, a document of an unknown schema or a broken task."""
    _check_schema(document.get("schema"))
    _tasks(document)


def _tasks(document: dict[str, Any]) -> list[BacklogTask]:
    """Every task the document holds, or ``UnreadableExportError`` naming the first fault."""
    try:
        return [BacklogTask.model_validate(item) for item in document["tasks"]]
    except (KeyError, TypeError, ValueError) as error:
        message = f"the export holds a task that cannot be read: {str(error).splitlines()[0]}"
        raise UnreadableExportError(message) from None


def _check_schema(schema: object) -> None:
    """Refuse a document in a format this module does not understand."""
    if schema != SCHEMA:
        message = f"unsupported export schema {schema}"
        raise UnreadableExportError(message)


__all__ = [
    "IMPORT_BY",
    "SCHEMA",
    "NotEmptyError",
    "UnreadableExportError",
    "check_document",
    "export",
    "import_backlog",
    "import_file",
    "read_export",
    "write_export",
]
