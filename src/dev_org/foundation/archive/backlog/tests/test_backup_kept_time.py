"""Each backlog backup is kept for its stated time, and no longer (LOG-R29, issue #6222)."""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from dev_org.foundation.archive.backlog import backup_write, lookup
from dev_org.foundation.state import forms
from dev_org.service.loop.loop_wiring.backlog_backup import take_daily_backup

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

TODAY = date(2026, 12, 31)


class _Source:
    """A stand-in tracker that hands back one entry."""

    def backlog_entries(self) -> list[dict[str, Any]]:
        return [{"number": 1, "kind": "issue", "title": "one"}]


def _seed(days_back: range) -> None:
    """Lay down one earlier backup for each number of days before today."""
    for back in days_back:
        day = TODAY - timedelta(days=back)
        path = backup_write.backup_path(day)
        path.parent.mkdir(parents=True, exist_ok=True)
        document = {"schema": lookup.SCHEMA, "taken": day.isoformat(), "entries": []}
        path.write_text(json.dumps(document), encoding="utf-8")


def _ages(folder: Path) -> set[int]:
    """How many days before today each backup left in ``folder`` was taken."""
    stems = (path.stem.removeprefix("backlog-") for path in folder.glob(lookup.FILE_GLOB))
    return {(TODAY - date.fromisoformat(stem)).days for stem in stems}


def test_a_backup_pass_removes_only_backups_older_than_the_kept_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Backups across twice the kept time: one daily pass keeps exactly the younger ones."""
    monkeypatch.setattr(forms, "state_dir", lambda: tmp_path)
    kept = backup_write.KEPT_DAYS
    _seed(range(1, 2 * kept + 1))
    folder = lookup.backup_dir()
    assert _ages(folder) == set(range(1, 2 * kept + 1))

    taken = take_daily_backup(_Source(), lambda *_: None, today=lambda: TODAY)

    assert taken is not None
    assert taken.parent == tmp_path / lookup.BACKUP_DIRNAME
    assert _ages(folder) == set(range(kept + 1))


def test_a_file_without_a_date_in_its_name_is_never_removed(tmp_path: Path) -> None:
    """Only a dated backup older than the kept time goes; anything else stays."""
    stray = tmp_path / "backlog-notes.json"
    stray.write_text("{}", encoding="utf-8")

    removed = backup_write.remove_expired(TODAY + timedelta(days=365), tmp_path)

    assert removed == []
    assert stray.is_file()
