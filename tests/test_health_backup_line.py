"""The health screen names a day without a stored backup (issue #4451)."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta

from dev_org.entries.commands import health
from dev_org.entries.commands.status.backup_line import BACKED_UP, MISSED, backup_lines

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


def _event(event_type: str, hours_ago: int) -> dict[str, object]:
    """One trace record of ``event_type`` from ``hours_ago`` hours before NOW."""
    return {"event_type": event_type, "occurred_at": (NOW - timedelta(hours=hours_ago)).isoformat()}


def test_a_fresh_backup_reads_as_stored() -> None:
    """A backup from this morning is named with its age, no alarm."""
    assert backup_lines([_event(BACKED_UP, 3)], now=NOW)[-1] == "backup  last stored 3h ago"


def test_no_backup_on_the_trace_is_a_missed_day() -> None:
    """A trace without any stored backup says so."""
    assert "MISSED" in backup_lines([], now=NOW)[-1]


def test_a_backup_older_than_a_day_is_a_missed_day() -> None:
    """A stored backup older than a day, with slack, reads as missed."""
    assert backup_lines([_event(BACKED_UP, 50)], now=NOW)[-1] == (
        "backup  MISSED: the last stored backup was 2 days ago"
    )


def test_a_missed_event_after_the_last_backup_is_a_missed_day() -> None:
    """The watch's missed-day event outweighs an older stored backup."""
    records = [_event(BACKED_UP, 20), _event(MISSED, 1)]
    assert "MISSED" in backup_lines(records, now=NOW)[-1]


def test_the_health_screen_shows_the_missed_backup_line(monkeypatch, capsys) -> None:
    """``dev-org health`` prints the backup line read from the trace."""
    records = [_event(MISSED, 1)]
    monkeypatch.setattr(health, "_now", lambda: NOW)
    monkeypatch.setattr(health, "_board", lambda _repo: [])
    monkeypatch.setattr(health, "_trace_rows", list)
    monkeypatch.setattr(health, "_live_issues", set)
    monkeypatch.setattr(health, "_loop_running", lambda: True)
    monkeypatch.setattr(health, "_blocked", lambda: None)
    monkeypatch.setattr(health, "_merge_pass_heartbeat", lambda **_: None)
    monkeypatch.setattr(health.service, "read_trace_records", lambda _path: records)
    assert health.health(argparse.Namespace()) == 0
    out = capsys.readouterr().out.splitlines()
    assert "backup  MISSED: no stored backup of the store on the trace" in out
