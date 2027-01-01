"""Looking back at a delivery asks only for its events (issue #3064).

The stand-in below offers the two event reads of a backward look and nothing
else, so a look that reached for another record would fail with AttributeError.
"""

from __future__ import annotations

from annotationlib import Format, get_annotations
from datetime import UTC, datetime, timedelta
from typing import get_protocol_members

import pytest

from dev_org.foundation.state.models import Event
from dev_org.service.journal.follow import watch

_BASE = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)


class _OnlyEventReads:
    """The two reads a backward look calls, over a fixed list of events."""

    def __init__(self, events: list[Event]) -> None:
        self._events = events

    def all_events(self) -> list[Event]:
        return list(self._events)

    def events_for_task(self, task_id: str) -> list[Event]:
        return [event for event in self._events if event.task_id == task_id]


def _event(minutes: int, task: str, kind: str, payload: dict[str, object]) -> Event:
    return Event(
        id=f"ev-{task}-{minutes}",
        event_type=kind,
        organization_id="o-1",
        project_id="p-1",
        task_id=task,
        attempt_id=f"a-{task}",
        source="test",
        payload=payload,
        occurred_at=_BASE + timedelta(minutes=minutes),
    )


@pytest.fixture
def two_deliveries(monkeypatch: pytest.MonkeyPatch) -> _OnlyEventReads:
    """Two deliveries' events, on a wide screen, with the time of reading left out."""
    monkeypatch.setenv("COLUMNS", "80")
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.setattr(watch, "_read_note", lambda: ", read now")
    monkeypatch.setattr("dev_org.foundation.support.text_fit.local", lambda moment: moment.astimezone(UTC))
    progress: dict[str, object] = {"files": ["a.py"], "files_changed": 1}
    return _OnlyEventReads(
        [
            _event(0, "t-GH-1", "loop.picked", {"lane": "lane-1"}),
            _event(1, "t-GH-1", "task.progress", progress),
            _event(2, "t-GH-1", "task.progress", progress),
            _event(3, "t-GH-2", "loop.picked", {"lane": "lane-2"}),
            _event(4, "t-GH-1", "cleanup.done", {}),
        ]
    )


def _printed(
    capsys: pytest.CaptureFixture[str],
    store: _OnlyEventReads,
    *,
    task: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> list[str]:
    """The lines one backward look prints."""
    assert watch.follow_lookback(store, task=task, since=since, until=until) == 0
    return capsys.readouterr().out.splitlines()


def test_a_look_back_at_one_task_needs_only_the_event_reads(
    two_deliveries: _OnlyEventReads, capsys: pytest.CaptureFixture[str]
) -> None:
    """One task's whole history prints the lines it printed before the contract."""
    assert _printed(capsys, two_deliveries, task="t-GH-1") == [
        "dev-org follow: 3 distinct step(s) for t-GH-1, read now",
        "09:00:00 loop.picked task=t-GH-1 attempt=a-t-GH-1 lane=lane-1 engine=test",
        "  model=- node=-",
        "09:01:00 task.progress task=t-GH-1 attempt=a-t-GH-1 lane=lane-1 engine=test",
        "  model=- node=- touched a.py x2",
        "09:04:00 cleanup.done task=t-GH-1 attempt=a-t-GH-1 lane=lane-1 engine=test",
        "  model=- node=-",
    ]
    assert _printed(capsys, two_deliveries, task="t-GH-9") == ["dev-org follow: no events for t-GH-9."]


def test_a_look_back_at_a_time_range_needs_only_the_event_reads(
    two_deliveries: _OnlyEventReads, capsys: pytest.CaptureFixture[str]
) -> None:
    """A time range prints the same lines as before, for every task or for one."""
    since, until = "2026-12-10T09:02:00+00:00", "2026-12-10T09:03:00+00:00"
    first = [
        "09:02:00 task.progress task=t-GH-1 attempt=a-t-GH-1 lane=- engine=test model=-",
        "  node=- touched a.py",
    ]
    assert _printed(capsys, two_deliveries, since=since, until=until) == [
        f"dev-org follow: 2 distinct step(s) from {since} to {until}, read now",
        *first,
        "09:03:00 loop.picked task=t-GH-2 attempt=a-t-GH-2 lane=lane-2 engine=test",
        "  model=- node=-",
    ]
    assert _printed(capsys, two_deliveries, task="t-GH-1", since=since, until=until) == [
        "dev-org follow: 1 distinct step(s) for t-GH-1, read now",
        *first,
    ]
    later = "2026-12-11T00:00:00+00:00"
    assert _printed(capsys, two_deliveries, since=later) == ["dev-org follow: no events in that range."]


def test_a_look_back_asks_for_no_more_than_the_event_reads() -> None:
    """Neither function takes a concrete store or the whole ``Store``, and the contract stays small."""
    # Read as text, since the module imports some of its types for checking only.
    looks = (watch.follow_lookback, watch._lookback_events)  # noqa: SLF001 - the contract of both is the point
    takes = [get_annotations(look, format=Format.STRING)["store"] for look in looks]
    assert takes == ["LookbackEvents | None", "LookbackEvents"]
    assert get_protocol_members(watch.LookbackEvents) == {"all_events", "events_for_task"}
