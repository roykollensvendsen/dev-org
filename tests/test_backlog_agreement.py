"""The run of days the backlog copy matched GitHub, and how status shows it (issue #4296)."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from dev_org.core.board.store import backlog_agreement, backlog_copy
from dev_org.core.board.store.backlog_agreement import agreement, agreement_document, agreement_line

if TYPE_CHECKING:
    import pathlib

OSLO = ZoneInfo("Europe/Oslo")
NOW = datetime(2026, 12, 26, 12, 0, tzinfo=OSLO)


def _look(day: int, payload: dict[str, object]) -> dict[str, object]:
    at = datetime(2026, 12, day, 9, 0, tzinfo=OSLO).isoformat()
    return {"event_type": "backlog.differs", "occurred_at": at, "payload": payload}


CLEAN: dict[str, object] = {"compared": 5, "differ": 0}
DIFF: dict[str, object] = {"issue": "4287", "title": "t", "stored": True, "fields": ["title"]}


def test_counts_clean_days_up_to_today_and_names_the_last_difference() -> None:
    records = [_look(22, DIFF), _look(23, CLEAN), _look(24, CLEAN), _look(25, CLEAN), _look(26, CLEAN)]
    found = agreement(records, NOW)
    assert found.days == 4
    assert found.broken_by == "difference"
    assert (found.last_issue, found.last_fields) == ("4287", ("title",))


def test_a_day_without_a_look_breaks_the_run_and_is_named() -> None:
    records = [_look(23, CLEAN), _look(24, CLEAN), _look(26, CLEAN)]
    found = agreement(records, NOW)
    assert found.days == 1
    assert found.broken_by == "no look"
    assert "no look on 2026-12-25" in agreement_line(found)


def test_status_line_and_document_carry_the_same_facts() -> None:
    found = agreement([_look(25, DIFF), _look(26, CLEAN)], NOW)
    line = agreement_line(found)
    assert "1 day(s) in a row" in line
    assert "#4287 (title)" in line
    document = agreement_document(found)
    assert document["days"] == 1
    at = "2026-12-25T09:00:00+01:00"
    assert document["last_difference"] == {"issue": "4287", "fields": ["title"], "at": at}


def test_the_record_read_is_the_one_the_comparison_writes() -> None:
    """The name kept here to avoid leaning on the comparison stays the one it writes (issue #4287)."""
    assert backlog_agreement.DIFFERS == backlog_copy.DIFFERS


def test_a_missing_trace_counts_no_days(tmp_path: pathlib.Path) -> None:
    """No trace means no look at all, never agreement."""
    found = backlog_agreement.agreement_from_trace(tmp_path / "follow.jsonl", NOW)
    assert (found.days, found.last_issue) == (0, None)
