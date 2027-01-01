"""The loop notices when its merge rate falls (t-GH-1147)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow import rate as flow_rate

if TYPE_CHECKING:
    from pathlib import Path

START = datetime(2026, 12, 16, 0, 0, tzinfo=UTC)


def _merged(at: datetime) -> dict[str, object]:
    return {"event_type": "pr.merged", "occurred_at": at.isoformat(), "payload": {"pr": "1"}}


def _ended(at: datetime, *, draft: bool) -> dict[str, object]:
    return {"event_type": "delivery.ended", "occurred_at": at.isoformat(), "payload": {"draft": draft}}


def _steady(until: datetime, per_hour: int = 4) -> list[dict[str, object]]:
    """A day of ``per_hour`` merges an hour, each from a non-draft attempt."""
    records: list[dict[str, object]] = []
    moment = until - timedelta(hours=24)
    step = timedelta(hours=1) / per_hour
    while moment < until:
        records += [_ended(moment, draft=False), _merged(moment)]
        moment += step
    return records


class _Rig:
    """A trace and a clock the watch reads, with the events it writes."""

    def __init__(self, records: list[dict[str, object]], now: datetime) -> None:
        self.records = records
        self.now = now
        self.events: list[tuple[str, dict[str, object]]] = []
        self.watch = flow_rate.FlowWatch(
            read=lambda: list(self.records),
            emit=lambda kind, payload: self.events.append((kind, payload)),
            now=lambda: self.now,
        )

    def cycle(self, minutes: int = 10) -> flow_rate.FlowFigures:
        self.now += timedelta(minutes=minutes)
        return self.watch.step()

    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.events]


def test_figures_cover_two_hours_and_a_day_baseline() -> None:
    now = START + timedelta(hours=24)
    records = [*_steady(now - timedelta(hours=2)), _ended(now - timedelta(minutes=30), draft=True)]
    figures = flow_rate.measure(records, now)
    assert figures.merges_per_hour == 0
    assert figures.draft_share == 1
    assert figures.baseline_merges_per_hour > 3
    assert figures.low


def test_a_fall_and_a_recovery_write_one_event_each() -> None:
    now = START + timedelta(hours=24)
    rig = _Rig(_steady(now), now)
    assert not rig.cycle().low
    # The merges stop: the two-hour rate drops under half the baseline.
    rig.now += timedelta(hours=2)
    for _ in range(4):
        rig.cycle()
    assert rig.kinds() == [flow_rate.DROPPED]
    payload = rig.events[0][1]
    assert payload["merges_per_hour"] == 0
    assert "baseline_merges_per_hour" in payload
    # The merges come back.
    rig.records += [_merged(rig.now + timedelta(minutes=k)) for k in range(1, 10)]
    rig.cycle()
    rig.cycle()
    assert rig.kinds() == [flow_rate.DROPPED, flow_rate.RECOVERED]


def test_drafts_over_half_the_attempts_count_as_low() -> None:
    now = START + timedelta(hours=24)
    rig = _Rig(_steady(now), now)
    rig.records += [_ended(now + timedelta(minutes=k), draft=True) for k in range(1, 60)]
    rig.cycle(minutes=60)
    rig.cycle()
    assert rig.kinds() == [flow_rate.DROPPED]


def test_a_single_low_cycle_writes_nothing() -> None:
    now = START + timedelta(hours=24)
    rig = _Rig(_steady(now), now)
    rig.now += timedelta(hours=2)
    assert rig.cycle().low
    rig.records += [_merged(rig.now + timedelta(minutes=k)) for k in range(1, 10)]
    rig.cycle()
    rig.cycle()
    assert rig.events == []


def test_a_restarted_loop_keeps_the_alarm_from_the_trace() -> None:
    now = START + timedelta(hours=26)
    alarm: dict[str, object] = {
        "event_type": flow_rate.DROPPED,
        "occurred_at": now.isoformat(),
        "payload": {},
    }
    rig = _Rig([*_steady(now - timedelta(hours=2)), alarm], now)
    rig.cycle()
    rig.cycle()
    assert rig.events == []


def test_status_reads_the_figures_and_the_alarm_from_the_trace(tmp_path: Path) -> None:
    now = START + timedelta(hours=26)
    trace = tmp_path / "follow.jsonl"
    records = [
        *_steady(now - timedelta(hours=2)),
        {"event_type": flow_rate.DROPPED, "occurred_at": now.isoformat()},
    ]
    lines = [json.dumps(record) for record in records] + ["not json", '{"event_type": "loop.merge"}']
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    document = flow_rate.status_document(trace, now)
    assert document["low"] is True
    assert document["merges_per_hour"] == 0
    assert "FLOW LOW" in flow_rate.status_lines(trace, now)[1]
    assert flow_rate.status_document(tmp_path / "missing.jsonl", now)["low"] is False
