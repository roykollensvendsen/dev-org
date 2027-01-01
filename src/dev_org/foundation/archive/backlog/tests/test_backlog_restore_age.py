"""A restored backlog backup is as old as the day it was taken (issue #5807, BOARD-R39).

The loop may pick from the stored tasks while GitHub cannot be read, but only
while the newest stored change is young. A restore that stamped its tasks with
the time of the restore made last week's backup look fresh.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.foundation.archive.backlog import backup_write, lookup, restore
from dev_org.foundation.state import InMemoryStore
from dev_org.service.board import stored_board_wiring
from dev_org.service.hosts import hub_store

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.foundation.state.store import BacklogStore

ENTRIES: list[dict[str, Any]] = [
    {"number": 1, "kind": "issue", "title": "one", "state": "open", "body": "", "labels": []},
    {"number": 2, "kind": "issue", "title": "two", "state": "closed", "body": "", "labels": []},
]


def _fallback(
    store: BacklogStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[list[str], dict[str, object]]:
    """The issues the loop picks from this store when GitHub is down, and its journal record."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(hub_store, "open_hub_store", lambda **_: store)
    records: list[dict[str, object]] = []
    read = stored_board_wiring.stored_tasks_fallback("down", lambda _, payload: records.append(payload))
    (record,) = records
    return [issue.external_id for issue in read.issues], record


def test_restore_stamps_every_change_with_the_day_the_backup_was_taken(tmp_path: Path) -> None:
    """Without a given time each change is stamped at the start of the backup's day in UTC."""
    path = backup_write.write_backup(ENTRIES, date(2026, 12, 20), tmp_path)
    store: BacklogStore = InMemoryStore()
    assert restore.restore_file(path, store) == 2
    changes = store.backlog_changes()
    assert {change.task_id for change in changes} == {"t-GH-1", "t-GH-2"}
    assert {change.changed_at for change in changes} == {datetime(2026, 12, 20, tzinfo=UTC)}


def test_a_given_time_still_decides_the_stamp(tmp_path: Path) -> None:
    """A caller that names a time gets that time, not the backup's day."""
    path = backup_write.write_backup(ENTRIES, date(2026, 12, 20), tmp_path)
    store: BacklogStore = InMemoryStore()
    given = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    restore.restore_file(path, store, at=given)
    assert {change.changed_at for change in store.backlog_changes()} == {given}


def test_a_restored_backup_from_two_days_ago_is_too_old_to_pick_from(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The loop's own fallback refuses the copy, though it was restored a moment ago."""
    taken = (datetime.now(UTC) - timedelta(days=2)).date()
    path = backup_write.write_backup(ENTRIES, taken, tmp_path)
    store: BacklogStore = InMemoryStore()
    restore.restore_file(path, store)
    issues, record = _fallback(store, tmp_path, monkeypatch)
    assert issues == []
    assert record["used"] is False
    assert "too old" in str(record["why"])


def test_the_same_backup_stamped_now_would_be_picked_from(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the stamp makes the copy too old: the same tasks stamped now are used."""
    path = backup_write.write_backup(ENTRIES, date(2026, 12, 20), tmp_path)
    store: BacklogStore = InMemoryStore()
    restore.restore_file(path, store, at=datetime.now(UTC))
    issues, record = _fallback(store, tmp_path, monkeypatch)
    assert issues == ["1"]
    assert record["used"] is True


@pytest.mark.parametrize(
    "day",
    [{}, {"taken": None}, {"taken": ""}, {"taken": "last week"}, {"taken": "2026-02-30"}],
    ids=["missing", "null", "empty", "words", "no-such-day"],
)
def test_a_backup_without_a_readable_day_is_refused_by_name(tmp_path: Path, day: dict[str, Any]) -> None:
    """The refusal names the file, and nothing is saved."""
    path = tmp_path / "backlog-2026-12-20.json"
    path.write_text(json.dumps({"schema": lookup.SCHEMA, "entries": ENTRIES} | day), encoding="utf-8")
    store: BacklogStore = InMemoryStore()
    with pytest.raises(restore.UnreadableBackupError, match=f"{path.name} does not say which day"):
        restore.restore_file(path, store)
    assert store.all_backlog_tasks() == []
    assert store.backlog_changes() == []
