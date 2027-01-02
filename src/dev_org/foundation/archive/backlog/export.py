"""Export and import the whole backlog graph as one versioned document (epic #4283).

Epic #4283 asks that every task can be exported and imported into an empty
dev-org, so the backlog survives the loss of a tracker or a machine
(docs/design/own-backlog.md, step 7). This module writes every task in the
stored backlog, with its dependencies and state, and every kept change to
them, to one JSON document in the versioned format ``dev-org.work.v2``.

The document's time is the time of the newest kept change, the moment the
copy stands at, so the same backlog always exports to the same bytes
(issue #4688). The import replays the kept changes in their stored order,
each with its own author and time, and then saves each task as the file
holds it, so an empty store that takes a file exports that file again. A
file written without changes is still imported: each task is saved as it
stands.

The import refuses a store that is not empty and changes nothing then, so a
document is never written over the tasks a live dev-org already holds. It
reads no tracker. ``export`` and ``import_backlog`` work on the document in
memory; ``write_export`` and ``import_file`` keep it as one JSON file at a
path the caller chooses. ``dev-org backlog export FILE`` and ``dev-org
backlog import FILE`` do both for the dev-org they run in (issues #4744,
#4688).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from dev_org.foundation.state.models import BacklogChange, BacklogTask

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.foundation.state.store import BacklogStore

#: The versioned format an export carries (docs/design/own-backlog.md). It
#: adds to today's ``dev-org.work.v1`` what that lacks: the dependencies and
#: the state of every stored task, closed ones too, and the tasks' history.
SCHEMA = "dev-org.work.v2"
#: The author a task imported back is attributed to, when the file's own
#: changes do not already bring it to the state the file holds.
IMPORT_BY = "import"
#: The time an export of a backlog without any kept change carries.
NO_CHANGE_YET = datetime(1970, 1, 1, tzinfo=UTC)


class UnreadableExportError(ValueError):
    """The export file cannot be read, or is not in a format this module knows."""


class NotEmptyError(ValueError):
    """The store already holds a task or a change row; an import refuses it."""

    def __init__(self, tasks: int, changes: int) -> None:
        """Name the empty-store rule, and how many tasks and change rows the store holds."""
        self.tasks = tasks
        self.changes = changes
        held = f"{_counted(tasks, 'task')} and {_counted(changes, 'change row')}"
        super().__init__(f"import refused: the store already holds {held}")


def _counted(number: int, word: str) -> str:
    """``number`` with ``word``, plural unless it is one."""
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


def refuse_unless_empty(store: BacklogStore) -> None:
    """Raise :class:`NotEmptyError`, naming what the store holds, unless it holds nothing."""
    tasks, changes = len(store.all_backlog_tasks()), len(store.backlog_changes())
    if tasks or changes:
        raise NotEmptyError(tasks, changes)


def export(store: BacklogStore) -> dict[str, Any]:
    """Every task in the backlog graph, and every change to one, as one document.

    The document carries the versioned schema, the time of the newest kept
    change, and the whole tasks (each with its ``dependencies`` and
    ``status``), so it is a copy to keep and a move to another dev-org.
    ``changes`` holds every kept change in stored order: its task, the fields
    it set, who made it and when. The document holds those four fields only,
    the layout ``src/dev_org/adapters/gateway/tests/test_work_export_v2.py``
    pins.
    """
    changes = store.backlog_changes()
    newest = max((change.changed_at for change in changes), default=NO_CHANGE_YET)
    return {
        "schema": SCHEMA,
        "exported_at": newest.isoformat(),
        "tasks": [task.model_dump(mode="json") for task in store.all_backlog_tasks()],
        "changes": [change.model_dump(mode="json") for change in changes],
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
    row: a document is only ever read into an empty dev-org. The file's kept
    changes are replayed first, then each task is saved as it stands, so the
    graph comes back with its dependencies and its history.
    """
    _check_schema(document.get("schema"))
    tasks = _tasks(document)
    steps = _replay_steps(document)
    refuse_unless_empty(store)
    for task, change in steps:
        store.save_backlog_task(task, by=change.changed_by, at=change.changed_at)
    moment = at or datetime.now(UTC)
    for task in tasks:
        store.save_backlog_task(task, by=by, at=moment)
    return [task.id for task in tasks]


def write_export(store: BacklogStore, path: Path) -> Path:
    """Write the whole backlog graph to the one JSON file at ``path``; return it."""
    return write_document(export(store), path)


def write_document(document: dict[str, Any], path: Path) -> Path:
    """Write an export document as sorted, indented JSON to ``path``; return it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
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
    """Refuse, with ``UnreadableExportError``, a document of an unknown schema, a broken task or change."""
    _check_schema(document.get("schema"))
    _tasks(document)
    _replay_steps(document)


def _tasks(document: dict[str, Any]) -> list[BacklogTask]:
    """Every task the document holds, or ``UnreadableExportError`` naming the first fault."""
    try:
        return [BacklogTask.model_validate(item) for item in document["tasks"]]
    except (KeyError, TypeError, ValueError) as error:
        message = _broken("task", error)
        raise UnreadableExportError(message) from None


def _replay_steps(document: dict[str, Any]) -> list[tuple[BacklogTask, BacklogChange]]:
    """Each kept change of the document, with the task as it stood once that change was made.

    A change sets only the fields it names, on top of the fields the task's
    earlier changes set; a task's first change sets them all. A change that
    cannot be read, or leaves its task incomplete, raises
    ``UnreadableExportError`` before anything is saved.
    """
    fields: dict[str, dict[str, Any]] = {}
    steps: list[tuple[BacklogTask, BacklogChange]] = []
    try:
        for item in document.get("changes") or []:
            change = BacklogChange.model_validate(item)
            fields.setdefault(change.task_id, {}).update(change.changed)
            steps.append((BacklogTask.model_validate(fields[change.task_id]), change))
    except (TypeError, ValueError) as error:
        message = _broken("change", error)
        raise UnreadableExportError(message) from None
    return steps


def _broken(what: str, error: Exception) -> str:
    """The one-line message for a task or change of the export that cannot be read."""
    return f"the export holds a {what} that cannot be read: {str(error).splitlines()[0]}"


def _check_schema(schema: object) -> None:
    """Refuse a document in a format this module does not understand."""
    if schema != SCHEMA:
        message = f"unsupported export schema {schema}"
        raise UnreadableExportError(message)


__all__ = [
    "IMPORT_BY",
    "NO_CHANGE_YET",
    "SCHEMA",
    "NotEmptyError",
    "UnreadableExportError",
    "check_document",
    "export",
    "import_backlog",
    "import_file",
    "read_export",
    "refuse_unless_empty",
    "write_document",
    "write_export",
]
