"""Needs you shows each open stall from the journal, with its rule and age (issue #2469, epic #1605).

The stall watch writes ``flow.stalled`` records to the journal, but the Needs
you list did not read them, so a caught stall stayed invisible to the owner.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from dev_org.core.observe.views.views.needs import open_stall_rows
from dev_org.entries.commands import needs as needs_command

READ_AT = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


def _record(event: str, rule: str, subject: str, minutes_ago: int) -> dict[str, object]:
    at = (READ_AT - timedelta(minutes=minutes_ago)).isoformat()
    return {"event_type": event, "occurred_at": at, "payload": {"rule": rule, "subject": subject}}


def _stalled(rule: str, subject: str, minutes_ago: int) -> dict[str, object]:
    return _record("flow.stalled", rule, subject, minutes_ago)


#: The four stalls of 18 Dec that epic #1605 names.
EPIC_STALLS = [
    _stalled("red-ready-pr", "PR #1573", 180),
    _stalled("green-behind-blocker", "PR #1597", 95),
    _stalled("green-not-armed", "PR #1590", 40),
    _stalled("skipped-again", "issue #1580", 12),
]


def test_each_open_stall_of_the_epic_shows_its_rule_subject_and_age() -> None:
    rows = open_stall_rows(EPIC_STALLS, READ_AT)
    assert rows == [
        "PR #1573  stalled: a required check failed, 180 min",
        "PR #1597  stalled: green but waiting behind a blocked PR, 95 min",
        "PR #1590  stalled: green but not set to merge, 40 min",
        "issue #1580  stalled: skipped again for the same reason, 12 min",
    ]


def test_a_cleared_stall_leaves_and_the_other_stays() -> None:
    journal = [
        _stalled("red-ready-pr", "PR #1573", 60),
        _stalled("green-not-armed", "PR #1590", 30),
        _record("flow.unstalled", "red-ready-pr", "PR #1573", 5),
    ]
    assert open_stall_rows(journal, READ_AT) == ["PR #1590  stalled: green but not set to merge, 30 min"]


def test_a_stall_whose_pull_request_closed_leaves() -> None:
    journal = [_stalled("red-ready-pr", "PR #1573", 60), _stalled("green-not-armed", "PR #1590", 30)]
    assert open_stall_rows(journal, READ_AT, closed={"PR #1590"}) == [
        "PR #1573  stalled: a required check failed, 60 min"
    ]


def test_a_repeated_stall_keeps_its_first_age() -> None:
    journal = [_stalled("red-ready-pr", "PR #1573", 60), _stalled("red-ready-pr", "PR #1573", 10)]
    assert open_stall_rows(journal, READ_AT) == ["PR #1573  stalled: a required check failed, 60 min"]


def test_a_journal_time_without_a_zone_still_gets_its_age() -> None:
    journal = [
        {
            "event_type": "flow.stalled",
            "occurred_at": "2026-12-18T11:30:00",
            "payload": {"rule": "red-ready-pr", "subject": "PR #1573"},
        }
    ]
    assert open_stall_rows(journal, READ_AT) == ["PR #1573  stalled: a required check failed, 30 min"]


def _needs_text(monkeypatch: pytest.MonkeyPatch, journal: list[dict[str, object]]) -> list[str]:
    """What ``dev-org needs`` prints for ``journal``, with the stall watch's memory holding one stall."""
    remembered = [{"rule": "green-not-armed", "subject": "PR #1590", "age_minutes": 30}]
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.open_stalls", lambda _now: remembered)
    monkeypatch.setattr("dev_org.entries.commands.status.needs_you_lines", lambda _overview: [])
    overview = SimpleNamespace(trace_records=journal, now=READ_AT, blocks={"needs_you": []})
    return needs_command.needs_lines(overview, [])  # type: ignore[arg-type]


def test_dev_org_needs_shows_each_journal_stall_once(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = _needs_text(monkeypatch, EPIC_STALLS)
    assert lines[0] == "STALLED 4"
    assert "PR #1573  stalled: a required check failed, 180 min" in lines
    assert sum("PR #1590" in line for line in lines) == 1


def test_dev_org_needs_drops_a_cleared_stall_on_the_next_read(monkeypatch: pytest.MonkeyPatch) -> None:
    journal = [
        _stalled("red-ready-pr", "PR #1573", 60),
        _record("flow.unstalled", "red-ready-pr", "PR #1573", 5),
    ]
    assert _needs_text(monkeypatch, journal) == [
        "STALLED 1",
        "PR #1590  stalled: green but not set to merge, 30 min",
    ]


@pytest.mark.speed
def test_a_thousand_stalls_draw_in_under_a_fifth_of_a_second() -> None:
    journal = [_stalled("green-not-armed", f"PR #{n}", n % 300) for n in range(1000)]
    started = time.perf_counter()
    rows = open_stall_rows(journal, READ_AT)
    assert time.perf_counter() - started < 0.2
    assert len(rows) == 1000
