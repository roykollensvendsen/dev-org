"""The delivery totals of one fixed trace, pinned field by field (issue #2250).

The trace holds at least one record of every event the fold counts, so a
change to how each event is counted shows up here as a changed number.
"""

from __future__ import annotations

from datetime import UTC, datetime

from dev_org.core.observe.log.log import LogRecord
from dev_org.core.observe.report.report.model import Count, Deliveries, StoppedMost
from dev_org.core.observe.report.report.step_in_rows import StepInRow
from dev_org.core.observe.report.report.totals import DeliveryTotals, delivery_totals


def _record(event_type: str, minute: str, issue: int, **payload: object) -> LogRecord:
    """One log record of attempt 1 of ``issue``, at 10:``minute`` UTC."""
    return LogRecord.from_dict(
        {
            "event_type": event_type,
            "occurred_at": f"2026-12-20T10:{minute}:00Z",
            "issue": issue,
            "attempt": 1,
            "payload": payload,
        }
    )


def _money(amount: str) -> dict[str, object]:
    """A turn's used block reporting ``amount`` of money."""
    return {"money": {"amount": amount, "currency": "USD"}}


TRACE = [
    _record("delivery.started", "00", 7),
    _record("delivery.started", "01", 8),
    _record("delivery.started", "02", 9),
    _record("pr.opened", "05", 7, pr=100),
    _record("pr.opened", "06", 8, pr=101),
    _record("work.committed", "07", 7),
    _record("operator.said", "08", 8),
    _record("issue.edited", "09", 9, by="operator"),
    _record("operator.answered", "09", 9),
    _record("pr.checks", "10", 8, pr=101, outcome="failed"),
    _record("checks.local", "11", 9, outcome="failed"),
    _record("session.ended", "12", 7, used=_money("0.5")),
    _record("session.ended", "13", 9, stop_reason="out_of_time", used=_money("0.25")),
    _record("pr.merged", "20", 7, pr=100),
    _record("delivery.finished", "21", 9, reason="out_of_time"),
    _record("delivery.finished", "22", 8, reason="pr_closed"),
    _record("delivery.started", "30", 10),
    _record("issue.closed", "40", 10),
]


def test_a_fixed_trace_gives_the_same_totals_in_every_field():
    """Every field of the result, for one record of each counted event."""
    assert delivery_totals(TRACE) == DeliveryTotals(
        deliveries=Deliveries(
            pull_requests_opened=Count(value=2),
            merged=Count(value=1),
            closed_without_merge=Count(value=1),
            still_open=Count(value=0),
            opening_to_merge_median_s=Count(value=900),
            landed_with_no_repair=Count(value=1),
            ran_out_of_time=Count(value=1),
            checks_failed_on_pr=Count(value=1),
            attempts=Count(value=4),
            most_at_once=Count(value=3),
            operator_step_ins=Count(value=3),
            reviews_asking_changes=Count(),
            cost="0.75",
        ),
        stopped_most=StoppedMost(cause="a pull request was closed without a merge", value=1, of=2),
        step_ins=(
            StepInRow(at=datetime(2026, 12, 20, 10, 8, tzinfo=UTC), issue=8, kind="said"),
            StepInRow(at=datetime(2026, 12, 20, 10, 9, tzinfo=UTC), issue=9, kind="edited"),
            StepInRow(at=datetime(2026, 12, 20, 10, 9, tzinfo=UTC), issue=9, kind="answered"),
        ),
    )


def test_a_turn_without_money_leaves_the_cost_unknown():
    """One silent turn makes the whole cost unknown, never a partial sum."""
    trace = [*TRACE, _record("session.ended", "41", 10)]
    assert delivery_totals(trace).deliveries.cost is None


def test_an_empty_log_counts_nothing():
    """No records: zero counts where the log proves zero, unknown elsewhere."""
    totals = delivery_totals([])
    assert totals.deliveries.attempts == Count(value=0)
    assert totals.deliveries.most_at_once == Count(value=None)
    assert totals.stopped_most == StoppedMost()
