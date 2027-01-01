"""The backlog export carries each task's history of changes (issue #5690, epic #4283).

A copy of the backlog also tells who changed a task and when. The changes are
written only: reading them back into an empty store is a later slice, so a
file without them must still give the same tasks.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.adapters.gateway import migration
from dev_org.foundation.archive.backlog import export as backlog_export
from dev_org.foundation.state import InMemoryStore
from dev_org.foundation.state.models import BacklogTask

if TYPE_CHECKING:
    from pathlib import Path

DAY = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)


def _store() -> InMemoryStore:
    """Two tasks saved out of ID order, the first of them then closed by somebody else."""
    store = InMemoryStore()
    late = BacklogTask(id="t-2", title="The part", author="roy", dependencies=["t-1"])
    store.save_backlog_task(late, by="roy", at=DAY)
    store.save_backlog_task(
        BacklogTask(id="t-1", title="The epic", author="roy"), by="github", at=DAY + timedelta(hours=1)
    )
    store.save_backlog_task(
        late.model_copy(update={"status": "closed"}), by="dev-org", at=DAY + timedelta(hours=2)
    )
    return store


def test_the_export_holds_every_change_row_in_order(tmp_path: Path) -> None:
    """The written file lists each change as stored: its task, its fields, who and when."""
    store = _store()

    path = backlog_export.write_export(store, tmp_path / "export.json")

    changes = json.loads(path.read_text(encoding="utf-8"))["changes"]
    assert [(row["task_id"], row["changed_by"], row["changed_at"]) for row in changes] == [
        ("t-2", "roy", "2026-12-29T12:00:00Z"),
        ("t-1", "github", "2026-12-29T13:00:00Z"),
        ("t-2", "dev-org", "2026-12-29T14:00:00Z"),
    ]
    assert changes[0]["changed"]["title"] == "The part"
    assert changes[2]["changed"] == {"status": "closed"}
    assert changes == [change.model_dump(mode="json") for change in store.backlog_changes()]


def test_a_file_without_changes_still_imports(tmp_path: Path) -> None:
    """A file written before the export carried history gives the same tasks, by either reader."""
    source = _store()
    document = backlog_export.export(source)
    del document["changes"]
    path = tmp_path / "old-export.json"
    path.write_text(json.dumps(document), encoding="utf-8")

    target = InMemoryStore()
    assert backlog_export.import_file(path, target) == ["t-1", "t-2"]

    assert target.all_backlog_tasks() == source.all_backlog_tasks()
    assert migration.read_work_v2(path) == source.all_backlog_tasks()
