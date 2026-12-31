"""The record keeps every time in UTC; the view shows it in local time (LOG-R13).

Both halves run against a temporary log store, never the operator's log
(LOG-R9). The zone is set to Europe/Oslo, which is one hour ahead of UTC
in winter, so a stored ``08:00:05Z`` must read as ``09:00`` on screen.
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import pytest

from dev_org import cli
from dev_org.core.log import LOG_DIR_ENV, FileLogStore, make_record

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

OSLO = ZoneInfo("Europe/Oslo")
#: A winter moment, given in local Oslo time: 09:00:05 there is 08:00:05 UTC.
LOCAL_WINTER_MOMENT = datetime(2026, 12, 2, 9, 0, 5, tzinfo=OSLO)
UTC_SUFFIXES = ("Z", "+00:00")


@pytest.fixture
def oslo_zone(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Run the test with the process's local zone set to Europe/Oslo."""
    monkeypatch.setenv("TZ", "Europe/Oslo")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _write_picked(store: FileLogStore) -> None:
    """Write one picked event through the journal, its time given in local time."""
    store.append(
        make_record(
            "delivery.picked",
            "example/shop",
            {"title": "The cart total includes shipping", "priority": 1, "reason": "highest_priority"},
            issue=11,
            text="The cart total includes shipping",
            occurred_at=LOCAL_WINTER_MOMENT,
        )
    )


def _time_fields(stored: dict[str, object]) -> dict[str, object]:
    """Every field of a stored record, envelope and payload, that holds a time."""
    payload = stored.get("payload")
    fields = {key: value for key, value in stored.items() if key.endswith("_at")}
    if isinstance(payload, dict):
        fields.update({f"payload.{key}": value for key, value in payload.items() if key.endswith("_at")})
    return fields


@pytest.mark.usefixtures("oslo_zone")
def test_every_time_in_the_stored_record_is_utc(tmp_path: Path) -> None:
    """A local time and a local clock still land in the record as UTC (LOG-R13, AC1)."""
    store = FileLogStore(tmp_path, clock=lambda: datetime(2026, 12, 2, 9, 0, 6, tzinfo=OSLO))
    _write_picked(store)
    lines = (tmp_path / "events.jsonl").read_text(encoding="utf-8").splitlines()
    stored = json.loads(lines[-1])
    assert stored["schema"] == "dev-org.event.v1"
    fields = _time_fields(stored)
    assert {"occurred_at", "recorded_at"} <= set(fields)
    for name, value in fields.items():
        assert isinstance(value, str), name
        assert value.endswith(UTC_SUFFIXES), f"{name} is not UTC: {value}"
    assert stored["occurred_at"] == "2026-12-02T08:00:05Z"


@pytest.mark.usefixtures("oslo_zone")
def test_the_log_shows_the_stored_utc_time_in_local_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org log`` in Europe/Oslo shows 08:00Z as 09:00, an hour ahead in winter (LOG-R13, AC2)."""
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path))
    _write_picked(FileLogStore(tmp_path))
    assert cli.main(["log"]) == 0
    out = capsys.readouterr().out
    event_lines = [line for line in out.splitlines() if "#11" in line and "picked" in line]
    assert len(event_lines) == 1
    assert event_lines[0].startswith("09:00")
    assert "08:00" not in event_lines[0]
    assert "-- Wednesday 2 December 2026 --" in out
