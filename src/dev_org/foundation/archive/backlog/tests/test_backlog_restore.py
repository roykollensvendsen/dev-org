"""Bring the backlog backup back into an empty store (issue #5126, epic #4283).

The store is becoming the only full copy of the backlog, so the daily backup
must be readable back into an empty dev-org. ``dev_org.foundation.archive.backlog.restore``
reads one backup file and saves every issue entry as a stored task; a file
it cannot read is refused by name and the store is left unchanged.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.adapters.gateway.github.backlog_copy import backlog_entry
from dev_org.foundation.archive.backlog import backup_write, restore
from dev_org.foundation.state import InMemoryStore
from dev_org.foundation.state.models import BacklogTask
from dev_org.service.loop.loop_wiring.backlog_backup import take_daily_backup

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.foundation.state.store import BacklogStore

DAY = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
#: The fields a backup carries for an issue, compared one by one after a restore.
FIELDS = ("id", "title", "text", "status", "labels", "priority", "tracker_numbers")


def _entry(number: int, *, kind: str = "issue", **fields: Any) -> dict[str, Any]:
    """One backup entry in the shape the GitHub reader writes."""
    entry = {
        "number": number,
        "kind": kind,
        "title": f"task {number}",
        "state": "open",
        "body": "",
        "labels": [],
    }
    return entry | fields


def _stored_backlog() -> BacklogStore:
    """A store holding an open and a closed issue, as the fill keeps them."""
    store: BacklogStore = InMemoryStore()
    tasks = [
        BacklogTask(
            id="t-GH-1",
            title="the epic",
            text="Why it matters.",
            status="open",
            labels=["prio:2", "type:epic"],
            priority="P1",
            author="github",
            tracker_numbers={"github": 1},
        ),
        BacklogTask(
            id="t-GH-2",
            title="the part",
            text="",
            status="closed",
            labels=[],
            author="github",
            tracker_numbers={"github": 2},
        ),
    ]
    for task in tasks:
        store.save_backlog_task(task, by="github", at=DAY)
    return store


def _entry_of(task: BacklogTask) -> dict[str, Any]:
    """The backup entry a stored task is written as, the GitHub reader's shape."""
    number = task.tracker_numbers["github"]
    return _entry(number, title=task.title, body=task.text, state=task.status, labels=list(task.labels))


def _fields(store: BacklogStore) -> list[dict[str, Any]]:
    """Each stored task's backed-up fields, in ID order."""
    dumped = [task.model_dump(mode="json") for task in store.all_backlog_tasks()]
    return [{name: task[name] for name in FIELDS} for task in sorted(dumped, key=lambda task: task["id"])]


def test_restore_saves_every_issue_entry_and_counts_them(tmp_path: Path) -> None:
    """Each issue entry becomes a stored task with its number, title, text, state and labels."""
    entries = [
        _entry(7, title="seven", body="the text", state="closed", labels=["prio:1", "bug"]),
        _entry(8),
        _entry(9, kind="pull_request"),
    ]
    path = backup_write.write_backup(entries, date(2026, 12, 27), tmp_path)
    store: BacklogStore = InMemoryStore()
    assert restore.restore_file(path, store, at=DAY) == 2
    seven = store.get_backlog_task("t-GH-7")
    assert seven is not None
    assert (seven.title, seven.text, seven.status) == ("seven", "the text", "closed")
    assert (seven.labels, seven.priority, seven.tracker_numbers) == (["prio:1", "bug"], "P0", {"github": 7})
    assert store.get_backlog_task("t-GH-9") is None


@pytest.mark.parametrize(
    "content",
    [
        json.dumps({"schema": "dev-org.work.v2", "entries": [_entry(1)]}),
        "{ not json",
        json.dumps(
            {
                "schema": "dev-org.backlog-backup.v1",
                "taken": "2026-12-27",
                "entries": [{"kind": "issue", "title": "no number"}],
            }
        ),
    ],
    ids=["other-schema", "not-json", "broken-entry"],
)
def test_unreadable_backup_is_refused_by_name_and_store_unchanged(tmp_path: Path, content: str) -> None:
    """A backup of another schema, or one that cannot be parsed, is refused naming the file."""
    path = tmp_path / "backlog-2026-12-27.json"
    path.write_text(content, encoding="utf-8")
    store: BacklogStore = InMemoryStore()
    with pytest.raises(restore.UnreadableBackupError, match=path.name):
        restore.restore_file(path, store, at=DAY)
    assert store.all_backlog_tasks() == []
    assert store.backlog_changes() == []


def test_restore_into_a_store_that_holds_tasks_is_refused(tmp_path: Path) -> None:
    """A store that already holds a task keeps exactly what it held."""
    path = backup_write.write_backup([_entry(1)], date(2026, 12, 27), tmp_path)
    store = _stored_backlog()
    before = _fields(store)
    with pytest.raises(ValueError, match="already holds"):
        restore.restore_file(path, store, at=DAY)
    assert _fields(store) == before


def test_backup_of_a_stored_backlog_restores_the_same_tasks(tmp_path: Path) -> None:
    """A backup written from one store and restored into an empty one gives the same tasks."""
    source = _stored_backlog()
    entries = [_entry_of(task) for task in source.all_backlog_tasks()]
    path = backup_write.write_backup(entries, date(2026, 12, 27), tmp_path)
    target: BacklogStore = InMemoryStore()
    assert restore.restore_file(path, target, at=DAY) == len(entries)
    assert _fields(target) == _fields(source)


class _GitHubRows:
    """The entry source the merge pass hands the daily backup, fed with GitHub issue rows."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def backlog_entries(self) -> list[dict[str, Any]]:
        """Each row turned into an entry the way the GitHub reader turns it."""
        return [backlog_entry(row) for row in self.rows]


def test_the_daily_backup_the_loop_takes_restores_every_issue(tmp_path: Path) -> None:
    """The backup the loop writes from GitHub's rows restores its issues, label names and all."""
    rows = [
        {"number": 3, "title": "three", "state": "open", "body": "why", "labels": [{"name": "prio:2"}]},
        {"number": 4, "title": "four", "state": "closed", "body": None, "labels": []},
        {"number": 5, "title": "a fix", "state": "closed", "pull_request": {"url": "x"}},
    ]
    path = take_daily_backup(_GitHubRows(rows), lambda *_: None, today=DAY.date, directory=tmp_path)
    assert path is not None
    store: BacklogStore = InMemoryStore()
    assert restore.restore_file(path, store, at=DAY) == 2
    three = store.get_backlog_task("t-GH-3")
    assert three is not None
    assert (three.title, three.text, three.status, three.labels) == ("three", "why", "open", ["prio:2"])
    four = store.get_backlog_task("t-GH-4")
    assert four is not None
    assert (four.text, four.status, four.labels) == ("", "closed", [])
