"""Export and import the whole backlog graph as one versioned document (epic #4283).

Epic #4283 asks that every task can be exported and imported into an empty
dev-org, so the backlog survives the loss of a tracker or a machine
(docs/design/own-backlog.md, step 7). This module writes every task in the
stored backlog, with its dependencies and state, to one JSON document in the
versioned format ``dev-org.work.v2``, and imports such a document back into
an empty store.

The import refuses a store that is not empty and changes nothing then, so a
document is never written over the tasks a live dev-org already holds. It
reads no tracker and opens no file: the caller hands in the store and the
document, and the document comes back in exactly the shape the export wrote.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from dev_org.state.models import BacklogTask

if TYPE_CHECKING:
    from dev_org.state.store import BacklogStore

#: The versioned format an export carries (docs/design/own-backlog.md). It
#: adds to today's ``dev-org.work.v1`` what that lacks: the dependencies and
#: the kept change history.
SCHEMA = "dev-org.work.v2"
#: The author a task imported back is attributed to, since the import saves
#: each task as it stands rather than rewriting the original change rows.
IMPORT_BY = "import"


class NotEmptyError(ValueError):
    """The store already holds a task or a change row; an import refuses it."""

    def __init__(self) -> None:
        """Name the empty-store rule the import refused."""
        message = "import refused: the store already holds a task or a change row"
        super().__init__(message)


def export(store: BacklogStore) -> dict[str, Any]:
    """Every task in the backlog graph, with dependencies and state, as one document.

    The document carries the versioned schema, when it was taken, the whole
    tasks (each with its ``dependencies`` and ``status``), and the kept change
    history, so it is a copy to keep and a move to another dev-org.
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
    tasks = [BacklogTask.model_validate(item) for item in document["tasks"]]
    if store.all_backlog_tasks() or store.backlog_changes():
        raise NotEmptyError
    moment = at or datetime.now(UTC)
    for task in tasks:
        store.save_backlog_task(task, by=by, at=moment)
    return [task.id for task in tasks]


def _check_schema(schema: object) -> None:
    """Refuse a document in a format this module does not understand."""
    if schema != SCHEMA:
        message = f"unsupported export schema {schema}"
        raise ValueError(message)


__all__ = ["IMPORT_BY", "SCHEMA", "NotEmptyError", "export", "import_backlog"]
