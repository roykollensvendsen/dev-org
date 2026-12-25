"""Needs you shows each stall the trace still holds open (issue #1756, epic #1605).

The stall watch writes ``flow.stalled`` and ``flow.unstalled`` into the trace,
but Needs you read only the watch's own small memory file. These tests feed
trace records to the view's own world builder and read the rows it would draw.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest

from dev_org.core.stall import watch as stall_watch
from dev_org.follow import needs
from dev_org.tui import command

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


def _record(event: str, rule: str, subject: str, minutes_ago: int) -> dict[str, object]:
    return {
        "event_type": event,
        "occurred_at": (NOW - timedelta(minutes=minutes_ago)).isoformat(),
        "payload": {"rule": rule, "subject": subject},
    }


def _stall_rows(records: list[dict[str, object]]) -> list[tuple[str, str, str, int]]:
    world = command.world_from({"records": records}, NOW)
    return [row for row in world.needs if isinstance(row, tuple) and str(row[2]).startswith("stalled")]


def test_an_open_stall_shows_with_its_rule_subject_and_age() -> None:
    rows = _stall_rows([_record("flow.stalled", stall_watch.GREEN_NOT_ARMED, "PR #1701", 30)])
    assert rows == [("dev-org", "PR #1701", needs.STALL_WHY[stall_watch.GREEN_NOT_ARMED], 30)]


def test_a_hold_put_back_reaches_the_owner_in_plain_words() -> None:
    """The stall of issue #1602 shows to the owner as a hold put back after their removal (issue #4200)."""
    rows = _stall_rows([_record("flow.stalled", stall_watch.HOLD_PUT_BACK, "PR #1584", 6)])
    assert rows == [("dev-org", "PR #1584", "stalled: a hold was put back after you removed it", 6)]


def test_a_closed_stall_is_gone_and_a_repeat_ages_from_the_first() -> None:
    rows = _stall_rows(
        [
            _record("flow.stalled", stall_watch.RED_NOT_HANDED_BACK, "PR #1702", 50),
            _record("flow.stalled", stall_watch.LANE_ON_CLOSED, "issue #1703", 40),
            _record("flow.unstalled", stall_watch.RED_NOT_HANDED_BACK, "PR #1702", 10),
            _record("flow.stalled", stall_watch.LANE_ON_CLOSED, "issue #1703", 5),
        ]
    )
    assert rows == [("dev-org", "issue #1703", needs.STALL_WHY[stall_watch.LANE_ON_CLOSED], 40)]


def test_the_same_stall_from_trace_and_memory_shows_once() -> None:
    record = _record("flow.stalled", stall_watch.GREEN_NOT_ARMED, "PR #1701", 30)
    remembered = [{"rule": stall_watch.GREEN_NOT_ARMED, "subject": "PR #1701", "age_minutes": 31}]
    world = command.world_from({"records": [record]}, NOW, stalls=remembered)
    assert [row for row in world.needs if row[1] == "PR #1701"] == [
        ("dev-org", "PR #1701", needs.STALL_WHY[stall_watch.GREEN_NOT_ARMED], 30)
    ]


@pytest.mark.speed
def test_ten_thousand_records_build_needs_within_a_fifth_of_a_second() -> None:
    records: list[dict[str, object]] = []
    for n in range(10_000):
        if n % 100 == 0:
            records.append(_record("flow.stalled", stall_watch.GREEN_NOT_ARMED, f"PR #{n}", 60))
        elif n % 100 == 50:
            records.append(_record("flow.unstalled", stall_watch.GREEN_NOT_ARMED, f"PR #{n - 50}", 10))
        else:
            records.append({"event_type": "session.started", "occurred_at": NOW.isoformat(), "payload": {}})
    records.append(_record("flow.stalled", stall_watch.GREEN_NOT_ARMED, "PR #1701", 20))
    # Processor time, best of five rounds: on a machine busy with other deliveries the
    # wall clock also counts the time spent waiting for a processor, which is not this code's.
    elapsed = float("inf")
    for _ in range(5):
        start = time.process_time()
        rows = _stall_rows(records)
        elapsed = min(elapsed, time.process_time() - start)
        if elapsed < 0.2:
            break
    assert rows == [("dev-org", "PR #1701", needs.STALL_WHY[stall_watch.GREEN_NOT_ARMED], 20)]
    assert elapsed < 0.2, f"Needs you took {elapsed:.3f} s"
