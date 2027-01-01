"""The dev-org.work.v2 export of every stored backlog task (epic #4283).

The export reads the tasks through the store's narrow task contract, so it
holds every task the store does, closed ones too: each task's own ID, title,
text, priority, status, labels, dependencies, author and one number per
tracker. It also holds every kept change to a task. It never reads the
settings, so a planted key in the settings cannot appear in the file. The
layout is pinned so a change to it fails the suite.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast

import pytest

from dev_org.adapters.gateway.local import LocalBoard, LocalBoardAdapter
from dev_org.adapters.gateway.migration import (
    WORK_V1,
    WORK_V2,
    BoardMigration,
    WorkExport,
    export_work_v2,
    read_work_v1,
    write_work_v2,
)
from dev_org.foundation.state.models import BacklogChange, BacklogTask
from dev_org.foundation.state.store import InMemoryStore
from dev_org.service import settings

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.foundation.state.store import BacklogStore

DAY = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


def _task(task_id: str = "t-1", **fields: object) -> BacklogTask:
    """A stored backlog task with the given overrides."""
    values: dict[str, object] = {"id": task_id, "title": f"Task {task_id}", "author": "owner"}
    values.update(fields)
    return BacklogTask.model_validate(values)


def _store_with(*tasks: BacklogTask) -> InMemoryStore:
    """An in-memory store holding the given tasks, saved by the store's own path."""
    store = InMemoryStore()
    for task in tasks:
        store.save_backlog_task(task, by="owner", at=DAY)
    return store


def test_the_export_holds_every_task_closed_ones_too() -> None:
    """Closed and open tasks alike are exported, each with all its fields."""
    open_task = _task(
        "t-1",
        text="An open task.",
        priority="P1",
        status="open",
        labels=["state", "slice"],
        dependencies=["t-0"],
        tracker_numbers={"github": 4286, "linear": 12},
    )
    closed_task = _task(
        "t-2",
        text="A delivered task.",
        priority="P2",
        status="closed",
        labels=["delivered"],
        dependencies=[],
        tracker_numbers={"github": 4287},
    )
    store = _store_with(open_task, closed_task)

    exported = export_work_v2(store)

    assert exported["schema"] == WORK_V2
    rows = {row["id"]: row for row in exported["tasks"]}
    assert rows["t-1"] == {
        "id": "t-1",
        "title": "Task t-1",
        "text": "An open task.",
        "priority": "P1",
        "status": "open",
        "labels": ["state", "slice"],
        "dependencies": ["t-0"],
        "author": "owner",
        "tracker_numbers": {"github": 4286, "linear": 12},
    }
    # The closed task comes along too, one number per tracker.
    assert rows["t-2"]["status"] == "closed"
    assert rows["t-2"]["tracker_numbers"] == {"github": 4287}


def test_the_export_reads_through_the_stores_narrow_task_contract() -> None:
    """The export asks the store only for its tasks and their changes, never the whole store."""

    class OnlyTasks:
        """A stand-in store that offers nothing but the tasks and their changes."""

        def all_backlog_tasks(self) -> list[BacklogTask]:
            return [_task("t-1", text="Only the tasks, please.")]

        def backlog_changes(self) -> list[BacklogChange]:
            return []

    exported = export_work_v2(cast("BacklogStore", OnlyTasks()))

    assert [row["id"] for row in exported["tasks"]] == ["t-1"]


def test_the_written_file_holds_every_task(tmp_path: Path) -> None:
    """The export is written as a JSON file that holds each task in full."""
    store = _store_with(_task("t-1", status="closed", dependencies=["t-0"]))

    written = write_work_v2(store, tmp_path / "work.json")

    data = json.loads(written.read_text(encoding="utf-8"))
    assert data["schema"] == WORK_V2
    assert data["tasks"][0]["dependencies"] == ["t-0"]
    assert data["tasks"][0]["status"] == "closed"


def test_a_planted_key_in_the_settings_never_appears_in_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A key the operator planted in the settings never reaches the export."""
    planted = "planted-secret-key-value"
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(settings, "KEYS_FILE", tmp_path / "keys.env")
    (tmp_path / "keys.env").write_text(f"ENGY_API_KEY={planted}\n", encoding="utf-8")
    store = _store_with(_task("t-1", text="A task that must not leak the key."))

    monkeypatch.setenv("ENGY_API_KEY", planted)
    as_text = write_work_v2(store, tmp_path / "work.json").read_text(encoding="utf-8")

    assert planted not in as_text
    assert "ENGY_API_KEY" not in as_text


def test_a_v1_file_can_still_be_read(tmp_path: Path) -> None:
    """The v2 export does not replace the v1 format a board migration reads.

    A v1 export (a board migration file, still the board contract's format) is
    read by the board migration's preview exactly as before; the v2 work export
    sits alongside it and does not disturb that path.
    """
    exported_v1: WorkExport = {
        "schema": WORK_V1,
        "project_id": "p-1",
        "exported_at": "2026-12-25T12:00:00+00:00",
        "issues": [
            {
                "external_id": "1",
                "internal_id": None,
                "title": "An issue",
                "status": "open",
                "priority": "P2",
                "labels": [],
                "body": "Body",
            }
        ],
    }
    v1_file = tmp_path / "work-v1.json"
    v1_file.write_text(json.dumps(exported_v1), encoding="utf-8")
    target = LocalBoardAdapter(board=LocalBoard(tmp_path / "board"))
    report = BoardMigration(source=target, target=target).preview(read_work_v1(v1_file))
    assert report.summary()["created"] == ["1"]


def test_reading_a_v2_file_as_v1_is_refused(tmp_path: Path) -> None:
    """The v1 reader names a file of another format instead of misreading it."""
    written = write_work_v2(_store_with(_task("t-1")), tmp_path / "work.json")

    with pytest.raises(ValueError, match=WORK_V1):
        read_work_v1(written)


def test_the_v2_layout_is_pinned() -> None:
    """A change to the v2 layout fails the suite, so a reader never drifts.

    The row's keys and values are compared exactly (the timestamp apart), so
    adding, renaming or dropping a field of the format turns this red.
    """
    task = _task(
        "t-1",
        text="A task.",
        priority="P0",
        status="open",
        labels=["a"],
        dependencies=["t-0"],
        tracker_numbers={"github": 7},
    )
    exported = export_work_v2(_store_with(task))

    assert exported["schema"] == WORK_V2
    assert isinstance(exported["exported_at"], str)
    assert exported["exported_at"]
    (row,) = exported["tasks"]
    assert row == {
        "id": "t-1",
        "title": "Task t-1",
        "text": "A task.",
        "priority": "P0",
        "status": "open",
        "labels": ["a"],
        "dependencies": ["t-0"],
        "author": "owner",
        "tracker_numbers": {"github": 7},
    }
    (change,) = exported["changes"]
    assert change == {
        "task_id": "t-1",
        "changed_at": "2026-12-25T12:00:00Z",
        "changed_by": "owner",
        "changed": row,
    }
    # The envelope holds only the four fields of the format.
    assert set(exported) == {"schema", "exported_at", "tasks", "changes"}
    assert set(row) == {
        "id",
        "title",
        "text",
        "priority",
        "status",
        "labels",
        "dependencies",
        "author",
        "tracker_numbers",
    }
