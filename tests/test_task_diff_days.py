"""The diff records say since when the stored tasks have agreed (issue #4616)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from dev_org.core.board.store.task_diff import DIFF_FAILED, DIFFED
from dev_org.core.board.store.task_diff_days import agreed_since

#: A silence of exactly this long is not yet a reset; a second longer is.
DAY = timedelta(hours=24)


def _record(kind: str, when: datetime, **payload: object) -> dict[str, Any]:
    """One comparison record as the trace keeps it."""
    return {"event_type": kind, "occurred_at": when.isoformat(), "payload": payload}


def _agree(when: datetime, compared: int = 3) -> dict[str, Any]:
    """A look that compared ``compared`` tasks and found no difference."""
    return _record(DIFFED, when, compared=compared, differ=0)


def test_the_since_is_the_oldest_agreeing_look_of_an_unbroken_run() -> None:
    now = datetime(2026, 12, 26, 12, tzinfo=UTC)
    records = [_agree(now - 2 * DAY), _agree(now - DAY), _agree(now)]
    assert agreed_since(records, now=now) == now - 2 * DAY


@pytest.mark.parametrize(
    "reset",
    [
        _record(DIFFED, datetime(2026, 12, 24, 12, tzinfo=UTC), compared=3, differ=1),
        _record(DIFF_FAILED, datetime(2026, 12, 24, 12, tzinfo=UTC), error="down"),
        # No comparison at all here, so the looks around it are two days apart.
        {"event_type": "loop.picked", "occurred_at": "2026-12-24T12:00:00+00:00"},
    ],
    ids=["a difference", "a failed comparison", "a silence"],
)
def test_a_difference_a_failure_or_a_silence_restarts_the_count(reset: dict[str, Any]) -> None:
    now = datetime(2026, 12, 26, 12, tzinfo=UTC)
    records = [_agree(now - 3 * DAY), reset, _agree(now - DAY), _agree(now)]
    assert agreed_since(records, now=now) == now - DAY


def test_a_silence_longer_than_a_day_restarts_the_count() -> None:
    now = datetime(2026, 12, 26, 12, tzinfo=UTC)
    records = [_agree(now - 2 * DAY - timedelta(seconds=1)), _agree(now - DAY), _agree(now)]
    assert agreed_since(records, now=now) == now - DAY


def test_a_loop_that_stopped_comparing_keeps_no_old_agreement() -> None:
    newest = datetime(2026, 12, 26, 12, tzinfo=UTC)
    records = [_agree(newest - DAY), _agree(newest)]
    assert agreed_since(records, now=newest + DAY) == newest - DAY
    assert agreed_since(records, now=newest + DAY + timedelta(seconds=1)) is None


def test_a_time_without_a_zone_is_read_as_utc() -> None:
    now = datetime(2026, 12, 26, 12, tzinfo=UTC)
    assert agreed_since([_agree(now.replace(tzinfo=None)), _agree(now)], now=now) == now


def test_no_records_means_no_agreement_to_count() -> None:
    assert agreed_since([], now=datetime(2026, 12, 26, 12, tzinfo=UTC)) is None


def test_a_newest_differing_look_has_no_agreement() -> None:
    now = datetime(2026, 12, 26, 12, tzinfo=UTC)
    records = [_agree(now - DAY), _record(DIFFED, now, compared=3, differ=1)]
    assert agreed_since(records, now=now) is None


def test_a_newest_failed_comparison_has_no_agreement() -> None:
    now = datetime(2026, 12, 26, 12, tzinfo=UTC)
    records = [_agree(now - DAY), _record(DIFF_FAILED, now, error="down")]
    assert agreed_since(records, now=now) is None


def test_a_comparison_whose_count_cannot_be_read_never_agrees() -> None:
    now = datetime(2026, 12, 26, 12, tzinfo=UTC)
    records = [_agree(now - DAY), _record(DIFFED, now, compared=3)]
    assert agreed_since(records, now=now) is None


def test_unrelated_records_are_skipped() -> None:
    now = datetime(2026, 12, 26, 12, tzinfo=UTC)
    records = [{"event_type": "loop.picked", "occurred_at": now.isoformat()}, _agree(now)]
    assert agreed_since(records, now=now) == now
