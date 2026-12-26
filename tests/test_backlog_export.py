"""Export and import the whole backlog graph as one document (epic #4283).

Step 7 of the own-backlog plan (epic #4283): every task can be exported and
imported into an empty dev-org, so the backlog survives the loss of a tracker
or a machine. ``dev_org.backlog.export`` writes the stored tasks, with their
dependencies and state, to one versioned document, and imports such a document
back into an empty store; a non-empty store is refused and left unchanged.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest

from dev_org import cli
from dev_org.backlog import export as backlog_export
from dev_org.commands import durable_store
from dev_org.gateway import migration
from dev_org.state import InMemoryStore
from dev_org.state.models import BacklogTask

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.state.store import BacklogStore

DAY = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def _task(task_id: str, *, title: str, deps: list[str] | None = None, **overrides: Any) -> BacklogTask:
    """One stored task, with its author and an optional dependency list."""
    return BacklogTask(id=task_id, title=title, author="github", dependencies=list(deps or []), **overrides)


def _graph() -> tuple[BacklogStore, list[str]]:
    """A small graph: an epic and one part that waits on it."""
    store: BacklogStore = InMemoryStore()
    store.save_backlog_task(_task("t-GH-1", title="the epic", status="open"), by="github", at=DAY)
    store.save_backlog_task(
        _task("t-GH-2", title="the part", deps=["t-GH-1"], priority="P1"), by="github", at=DAY
    )
    return store, ["t-GH-1", "t-GH-2"]


def test_export_carries_every_task_with_its_dependencies_and_state() -> None:
    """The document holds each task, its dependencies and its status, under the versioned schema."""
    store, _ids = _graph()
    document = backlog_export.export(store)
    assert document["schema"] == backlog_export.SCHEMA
    tasks = {task["id"]: task for task in document["tasks"]}
    assert set(tasks) == {"t-GH-1", "t-GH-2"}
    assert tasks["t-GH-2"]["dependencies"] == ["t-GH-1"]
    assert tasks["t-GH-1"]["status"] == "open"


def test_import_into_an_empty_store_gives_a_graph_equal_to_the_one_exported() -> None:
    """Importing the document into an empty store rebuilds the same tasks."""
    source, ids = _graph()
    document = backlog_export.export(source)
    target: BacklogStore = InMemoryStore()
    imported = backlog_export.import_backlog(document, target, at=DAY)
    assert imported == ids
    assert [task.model_dump(mode="json") for task in target.all_backlog_tasks()] == [
        task.model_dump(mode="json") for task in source.all_backlog_tasks()
    ]


def test_import_into_a_nonempty_store_is_refused_and_changes_nothing() -> None:
    """A store that already holds a task refuses the import and keeps its tasks."""
    source, _ids = _graph()
    document = backlog_export.export(source)
    target: BacklogStore = InMemoryStore()
    target.save_backlog_task(_task("t-GH-9", title="already here"), by="github", at=DAY)
    before = [task.model_dump(mode="json") for task in target.all_backlog_tasks()]
    with pytest.raises(backlog_export.NotEmptyError):
        backlog_export.import_backlog(document, target, at=DAY)
    assert [task.model_dump(mode="json") for task in target.all_backlog_tasks()] == before


def _dumped(store: BacklogStore) -> list[dict[str, Any]]:
    """Every task in ``store`` in the shape the export writes it."""
    return [task.model_dump(mode="json") for task in store.all_backlog_tasks()]


def _without_time(document: dict[str, Any]) -> dict[str, Any]:
    """The export document without the moment it was taken, which always differs."""
    return {key: value for key, value in document.items() if key != "exported_at"}


def test_an_exported_backlog_imports_whole_into_an_empty_dev_org(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The export command's file imports into an empty dev-org and exports back identically."""
    source, _ids = _graph()
    path = tmp_path / "backlog-export.json"
    monkeypatch.setattr(durable_store, "open_store", lambda **_: source)
    assert cli.main(["backlog", "export", "--file", str(path)]) == 0
    target: BacklogStore = InMemoryStore()
    monkeypatch.setattr(durable_store, "open_store", lambda **_: target)
    assert cli.main(["backlog", "import", "--file", str(path)]) == 0
    assert _without_time(backlog_export.export(target)) == _without_time(
        backlog_export.read_export(path)
    )


def test_a_graph_written_to_one_file_imports_equal_from_a_temporary_state_folder(
    tmp_path: Path,
) -> None:
    """Export a small graph to one file, import it into an empty store, and compare."""
    source, ids = _graph()
    path = backlog_export.write_export(source, tmp_path / "state" / "backlog-export.json")
    assert json.loads(path.read_text(encoding="utf-8"))["schema"] == backlog_export.SCHEMA
    target: BacklogStore = InMemoryStore()
    assert backlog_export.import_file(path, target) == ids
    assert _dumped(target) == _dumped(source)


def test_the_board_migrations_v2_file_imports_equal_into_an_empty_store(tmp_path: Path) -> None:
    """The work file the board migration writes is the same format, so it imports equal."""
    source, ids = _graph()
    path = migration.write_work_v2(source, tmp_path / "work.json")
    target: BacklogStore = InMemoryStore()
    assert backlog_export.import_file(path, target) == ids
    assert _dumped(target) == _dumped(source)


def test_the_document_holds_the_three_fields_of_the_format_only() -> None:
    """The envelope is the pinned v2 layout, so no second shape of the format exists."""
    store, _ids = _graph()
    assert set(backlog_export.export(store)) == {"schema", "exported_at", "tasks"}


def test_import_refuses_an_unknown_schema_and_leaves_the_store_empty() -> None:
    """A document in an unknown format is refused and writes nothing."""
    store: BacklogStore = InMemoryStore()
    with pytest.raises(ValueError, match="unsupported export schema"):
        backlog_export.import_backlog({"schema": "dev-org.work.v1", "tasks": []}, store, at=DAY)
    assert store.all_backlog_tasks() == []
    assert store.backlog_changes() == []
