"""The rate watch sees idle lanes and a slow fall (issue #3629)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.observe.flow.flow.diagnosis import Diagnosis
from dev_org.core.observe.flow.flow.lanes import SUPPLY_KIND, with_supply
from dev_org.core.observe.flow.flow.rate import DROPPED, FlowWatch, measure

LANES = 4
START = datetime(2026, 12, 22, 0, 0, tzinfo=UTC)
FALL = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
END = datetime(2026, 12, 24, 7, 51, tzinfo=UTC)


def _record(
    kind: str, at: datetime, task: str = "", payload: dict[str, object] | None = None
) -> dict[str, object]:
    return {"event_type": kind, "occurred_at": at.isoformat(), "task_id": task, "payload": payload or {}}


def _day_of_work(
    start: datetime, end: datetime, lanes: int, merges_per_hour: float
) -> list[dict[str, object]]:
    """``lanes`` busy lanes, each picking a 30-minute delivery back to back, and merges at a steady rate."""
    records: list[dict[str, object]] = []
    at, n = start, 0
    while at < end:
        for lane in range(lanes):
            task = f"GH-{n}-{lane}"
            records += [
                _record("loop.picked", at, task),
                _record("delivery.ended", at + timedelta(minutes=30), task),
            ]
        at += timedelta(minutes=30)
        n += 1
    if merges_per_hour > 0:
        step = timedelta(hours=1 / merges_per_hour)
        at = start
        while at < end:
            records.append(_record("pr.merged", at, payload={"pr": str(at.timestamp())}))
            at += step
    return records


def _starved(start: datetime, end: datetime) -> list[dict[str, object]]:
    """One lane in two hours busy, the rest held back: the groomer has stopped."""
    records = _day_of_work(start, end, 0, 6)
    at = start
    while at < end:
        records += [
            _record("loop.picked", at, "GH-9"),
            _record("delivery.ended", at + timedelta(minutes=30), "GH-9"),
        ]
        for number in range(5):
            reason = "not groomed" if number < 4 else "waiting on CI"
            records.append(
                _record("loop.skipped", at, f"GH-{number}", {"external_id": f"GH-{number}", "reason": reason})
            )
        at += timedelta(minutes=15)
    return records


def _trace() -> list[dict[str, object]]:
    """22 December busy, from 23.12 12.00 UTC the lanes starve while merges fall slowly."""
    return _day_of_work(START, FALL, LANES, 10) + _starved(FALL, END)


def test_lane_use_and_a_best_day_baseline_a_slow_fall_cannot_drag_down() -> None:
    figures = measure(_trace(), datetime(2026, 12, 24, 7, 0, tzinfo=UTC), LANES)
    assert figures.lane_use is not None
    assert figures.lane_use < 0.5
    assert figures.baseline_lane_use == 1.0
    assert figures.baseline_merges_per_hour >= 10
    assert figures.low


def test_idle_lanes_record_the_supply_side_with_skip_reasons_and_one_lesson() -> None:
    figures = measure(_trace(), datetime(2026, 12, 23, 14, 0, tzinfo=UTC), LANES)
    payload = figures.as_payload()
    assert payload["side"] == "supply"
    assert payload["skip_reasons"] == {"not groomed": 4, "waiting on CI": 1}
    empty = Diagnosis(FALL, END, {}, ())
    diagnosis = with_supply(empty, payload)
    assert [finding.kind for finding in diagnosis.findings] == [SUPPLY_KIND]
    assert diagnosis.findings[0].evidence["skip_reasons"] == {"not groomed": 4, "waiting on CI": 1}


def test_replaying_23_to_24_december_fires_the_drop_by_18_utc_naming_the_supply_side() -> None:
    trace = _trace()
    clock = [FALL]
    emitted: list[tuple[str, dict[str, object]]] = []
    watch = FlowWatch(
        read=lambda: [r for r in trace if str(r["occurred_at"]) <= clock[0].isoformat()],
        emit=lambda kind, payload: emitted.append((kind, payload)),
        now=lambda: clock[0],
        lanes=LANES,
    )
    fired_at = None
    while clock[0] <= END and fired_at is None:
        watch.step()
        if emitted:
            fired_at = clock[0]
        clock[0] += timedelta(minutes=5)
    assert fired_at is not None
    assert fired_at <= datetime(2026, 12, 23, 18, 0, tzinfo=UTC)
    kind, payload = emitted[0]
    assert kind == DROPPED
    assert payload["side"] == "supply"


def test_busy_lanes_name_the_merge_side() -> None:
    figures = measure(_trace(), datetime(2026, 12, 23, 6, 0, tzinfo=UTC), LANES)
    assert figures.as_payload()["side"] == "merge"
    assert not figures.supply_low
