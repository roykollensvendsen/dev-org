"""`dev-org flow` reports CI/check time from the durable event log (#265).

The measure is the time from a task's CI wait condition (``task.waiting``)
to the ``ci.result`` that resolves it. A log with no completed wait reports
unknown, never zero, so a missing measurement cannot masquerade as a fast
check.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from dev_org import cli
from dev_org.core.flow import check_time, flow_report
from dev_org.state.models import Event
from dev_org.state.store import InMemoryStore

BASE = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _event(
    event_id: str,
    event_type: str,
    task_id: str,
    at: datetime,
    *,
    payload: dict[str, object] | None = None,
) -> Event:
    return Event(
        id=event_id,
        event_type=event_type,
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        source="test",
        occurred_at=at,
        recorded_at=at,
        payload=payload or {},
    )


def _wait(task_id: str, at: datetime) -> Event:
    return _event(
        f"{task_id}-wait-{at.isoformat()}",
        "task.waiting",
        task_id,
        at,
        payload={"wait_condition": "ci:roykollensvendsen/dev-org:abc:checks", "next_action": "merge"},
    )


def _result(task_id: str, at: datetime, *, duration_seconds: float | None = None) -> Event:
    payload: dict[str, object] = {"state": "success", "outcome": "ready_for_merge"}
    if duration_seconds is not None:
        payload["duration_seconds"] = duration_seconds
    return _event(f"{task_id}-result-{at.isoformat()}", "ci.result", task_id, at, payload=payload)


def _three_waits() -> list[Event]:
    """Three completed waits of 60s, 120s, and 300s, in event order."""
    events: list[Event] = []
    for index, seconds in enumerate((60, 120, 300), start=1):
        task = f"t-{index}"
        start = BASE + timedelta(minutes=index * 10)
        events.append(_wait(task, start))
        events.append(_result(task, start + timedelta(seconds=seconds)))
    return events


def test_check_time_measures_each_completed_ci_wait() -> None:
    measured = check_time(_three_waits())

    assert measured.waits == 3
    assert measured.median_seconds == 120.0
    assert measured.p90_seconds == 300.0
    assert measured.latest_seconds == 300.0


def test_an_explicit_duration_is_preferred_over_the_wait_span() -> None:
    """A CI adapter that measured the check itself is more precise."""
    events = [
        _wait("t-1", BASE),
        _result("t-1", BASE + timedelta(minutes=20), duration_seconds=42.0),
    ]

    measured = check_time(events)

    assert measured.waits == 1
    assert measured.median_seconds == 42.0


def test_no_completed_wait_is_unknown_not_zero() -> None:
    measured = check_time([_wait("t-1", BASE)])

    assert measured.waits == 0
    assert measured.median_seconds is None
    assert measured.p90_seconds is None
    assert measured.latest_seconds is None


def test_flow_json_reads_the_durable_event_log(monkeypatch, capsys) -> None:
    store = InMemoryStore()
    for event in _three_waits():
        store.append_event(event)
    monkeypatch.setattr(cli, "_durable_store", lambda read_only=False: store)  # noqa: ARG005
    args = type("Args", (), {"json": True})()

    assert cli.flow(args) == 0

    report = json.loads(capsys.readouterr().out)
    assert report["durable_log_reachable"] is True
    assert report["check_time"] == {
        "waits": 3,
        "median_seconds": 120.0,
        "p90_seconds": 300.0,
        "latest_seconds": 300.0,
    }


def test_flow_json_reports_unknown_as_null(monkeypatch, capsys) -> None:
    store = InMemoryStore()
    monkeypatch.setattr(cli, "_durable_store", lambda read_only=False: store)  # noqa: ARG005
    args = type("Args", (), {"json": True})()

    assert cli.flow(args) == 0

    report = json.loads(capsys.readouterr().out)
    assert report["check_time"] == {
        "waits": 0,
        "median_seconds": None,
        "p90_seconds": None,
        "latest_seconds": None,
    }


def test_flow_says_when_the_durable_log_is_unreachable(monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli, "_durable_store", lambda read_only=False: None)  # noqa: ARG005
    args = type("Args", (), {"json": False})()

    assert cli.flow(args) == 0

    assert capsys.readouterr().out.strip() == "dev-org flow: durable log unreachable; check time unknown."


def test_flow_report_is_json_ready_without_events() -> None:
    assert flow_report([]) == {
        "check_time": {
            "waits": 0,
            "median_seconds": None,
            "p90_seconds": None,
            "latest_seconds": None,
        }
    }
