"""The stall watch reads the open stalls back out of the trace (issue #3214, epic #1605)."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

from dev_org.core.stall import watch
from dev_org.follow import needs as follow_needs

T0 = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)


def _record(event: str, minute: int, **payload: object) -> dict[str, object]:
    """One trace record of ``event`` at ``minute`` past T0."""
    at = (T0 + timedelta(minutes=minute)).isoformat()
    return {"event_type": event, "occurred_at": at, "payload": payload}


def _stalled(
    minute: int, rule: str = watch.RED_NOT_HANDED_BACK, subject: str = "PR #12"
) -> dict[str, object]:
    return _record("flow.stalled", minute, rule=rule, subject=subject)


def test_an_unrelieved_stall_is_open_with_its_rule_and_age() -> None:
    records = [_record("loop.merge", 0, message="#12 (red)"), _stalled(5)]

    stalls = watch.open_stalls(records, T0 + timedelta(minutes=50))

    assert stalls == [{"rule": watch.RED_NOT_HANDED_BACK, "subject": "PR #12", "age_minutes": 45}]


def test_a_cleared_stall_is_not_open() -> None:
    blocked = _stalled(1, watch.GREEN_BEHIND_BLOCKER, "PR #13")
    relief = _record(
        "flow.relieved", 2, rule=watch.GREEN_BEHIND_BLOCKER, blocker="PR #9", passed_over=["PR #13"]
    )
    cleared = _record("flow.unstalled", 3, rule=watch.RED_NOT_HANDED_BACK, subject="PR #12")
    other = _stalled(4, watch.CONFLICT_LEFT, "PR #12")

    stalls = watch.open_stalls([_stalled(0), blocked, relief, cleared, other], T0 + timedelta(minutes=10))

    assert stalls == [{"rule": watch.CONFLICT_LEFT, "subject": "PR #12", "age_minutes": 6}]


def test_a_stall_broken_again_is_open_once() -> None:
    cleared = _record("flow.unstalled", 3, rule=watch.RED_NOT_HANDED_BACK, subject="PR #12")
    records = [_stalled(0), cleared, _stalled(20), _stalled(25)]

    stalls = watch.open_stalls(records, T0 + timedelta(minutes=30))

    assert stalls == [{"rule": watch.RED_NOT_HANDED_BACK, "subject": "PR #12", "age_minutes": 10}]


def test_the_needs_screen_reads_open_stalls_through_the_watch() -> None:
    blocked = _stalled(1, watch.GREEN_BEHIND_BLOCKER, "PR #13")
    relief = _record("flow.relieved", 2, rule=watch.GREEN_BEHIND_BLOCKER, passed_over=["PR #13"])

    stalls = follow_needs.trace_stalls([_stalled(0), blocked, relief], T0 + timedelta(minutes=10))

    assert stalls == [{"rule": watch.RED_NOT_HANDED_BACK, "subject": "PR #12", "age_minutes": 10}]


def test_open_stalls_reads_a_long_trace_fast() -> None:
    records = [_record("loop.merge", i % 600, message="#1 (green)") for i in range(9_000)]
    for i in range(500):
        records.append(_stalled(i % 60, subject=f"PR #{i}"))
        records.append(_record("flow.unstalled", 61, rule=watch.RED_NOT_HANDED_BACK, subject=f"PR #{i}"))

    start = time.perf_counter()
    stalls = watch.open_stalls(records, T0 + timedelta(hours=12))
    elapsed = time.perf_counter() - start

    assert len(records) == 10_000
    assert stalls == []
    assert elapsed < 0.1
