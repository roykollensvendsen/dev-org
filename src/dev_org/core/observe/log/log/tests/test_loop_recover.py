"""A log whose loops died again and again gets each missing end once (LOG-R5, issue #2601).

``src/dev_org/core/observe/log/log/tests/test_log_steps.py`` pins the whole record for one lost loop at a
time;
this follows one log through several losses, each recovered in turn.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log import FileLogStore, LogRecord, LoopLog, make_record
from dev_org.core.observe.log.log_catalogue import EVENT_CATALOGUE

if TYPE_CHECKING:
    from pathlib import Path

_PROJECT = "example/shop"


class _Clock:
    """A clock that moves one minute each time it is read."""

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 2, 8, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def _delivery(event: str, issue: int, at: datetime) -> LogRecord:
    """One delivery event whose required fields are all unknown."""
    required = EVENT_CATALOGUE[event]["required_payload"]
    assert isinstance(required, list)
    payload: dict[str, object] = dict.fromkeys(required)
    if "used" in payload:
        payload["used"] = {"engine_s": None, "tokens": None, "money": None}
    claimed = ("used",) if "used" in payload else ()
    return make_record(event, _PROJECT, payload, issue=issue, claimed=claimed, occurred_at=at)


def _recovered(place: Path, clock: _Clock) -> list[LogRecord]:
    """What a new loop writes for the one that died, checked to be all it adds to the log."""
    before = FileLogStore(place).read_all()
    written = LoopLog(FileLogStore(place), _PROJECT, clock=clock).recover()
    assert FileLogStore(place).read_all() == [*before, *written]
    return written


def _is_the_end(end: LogRecord, *, cause: LogRecord | None, last: LogRecord, runs_on: list[int]) -> None:
    """Check the written end: the start it closes, the last event, and what runs on."""
    assert (end.event_type, end.text) == ("loop.stopped", "ended without a stop request")
    assert end.causation_id == (None if cause is None else cause.event_id)
    assert end.payload == {
        "reason": "lost",
        "ran_s": None,
        "last_event_at": last.occurred_at,
        "runs_on": runs_on,
    }


def test_each_loss_in_one_log_gets_its_end_once(tmp_path: Path) -> None:
    clock = _Clock()
    store = FileLogStore(tmp_path)
    assert _recovered(tmp_path, clock) == []  # an empty log

    start = LoopLog(store, _PROJECT, clock=clock).started()
    (end,) = _recovered(tmp_path, clock)  # a start without an end
    _is_the_end(end, cause=start, last=start, runs_on=[])
    assert _recovered(tmp_path, clock) == []  # every start has its end

    pause = LoopLog(store, _PROJECT, clock=clock).paused(reason="operator")
    assert pause is not None
    (end,) = _recovered(tmp_path, clock)  # a pause without an end
    _is_the_end(end, cause=None, last=pause, runs_on=[])

    start = LoopLog(store, _PROJECT, clock=clock).started()
    last = start
    for event, issue in (
        ("delivery.started", 12),
        ("delivery.started", 11),
        ("delivery.started", 13),
        ("delivery.finished", 11),
    ):
        last = store.append(_delivery(event, issue, clock()))
    (end,) = _recovered(tmp_path, clock)  # deliveries that started and ended in between
    _is_the_end(end, cause=start, last=last, runs_on=[12, 13])
    assert _recovered(tmp_path, clock) == []
