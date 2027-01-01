"""The running loop fills the durable store with what it missed while it was down (issue #5620)."""

from __future__ import annotations

import contextlib
import json
from typing import TYPE_CHECKING

import _pg
import psycopg
import pytest

from dev_org.foundation.state import PostgresStore
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.state.trace_file import append_record
from dev_org.service import settings
from dev_org.service.journal.sinks import catch_up
from dev_org.service.loop.loop_events import loop_event_sink

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from dev_org.foundation.state.models import Event


class _Store(InMemoryStore):
    """A store that can be down, break after some transactions, or refuse one kind of event."""

    def __init__(self) -> None:
        super().__init__()
        self.down = False
        self.transactions_left: int | None = None
        self.refused = ""

    def open(self) -> _Store | None:
        """The store, or None when it is down, as the hub's own opener answers."""
        return None if self.down else self

    @contextlib.contextmanager
    def atomic(self) -> Iterator[None]:
        """Fail as a lost database does, or count one transaction."""
        if self.transactions_left == 0:
            self.down = True
        if self.down:
            message = "server closed the connection unexpectedly"
            raise psycopg.OperationalError(message)
        if self.transactions_left is not None:
            self.transactions_left -= 1
        yield

    def reconstruct_events(self, events: list[Event]) -> int:
        """Add the events the store lacks, or none when one of them is refused."""
        if self.refused in [event.event_type for event in events]:
            message = "unsupported Unicode escape sequence"
            raise psycopg.DataError(message)
        held = {event.id for event in self.events}
        missing = [event for event in events if event.id not in held]
        self.events += missing
        return len(missing)

    def kinds(self) -> list[str]:
        """The kinds of the stored events, in the order they were stored."""
        return [event.event_type for event in self.events]


@pytest.fixture
def trace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The loop's trace in a folder of the test's own, with no wait between tries."""
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(catch_up, "RETRY_AFTER_S", 0.0)
    return tmp_path / "follow.jsonl"


@pytest.fixture
def store(trace: Path, monkeypatch: pytest.MonkeyPatch) -> _Store:
    """The hub's store, which the loop's sink opens the way it does in service."""
    assert trace.name == "follow.jsonl"
    kept = _Store()
    monkeypatch.setattr(catch_up, "open_hub_store", kept.open)
    return kept


def _delivery_event(trace: Path, kind: str, second: int, **fields: object) -> None:
    """One dated event a delivery wrote to the trace alone, because the store was down."""
    record = {
        "event_type": kind,
        "task_id": "t-GH-7",
        "attempt_id": "a-7",
        "title": "Seven",
        "source": "claude-code",
        "occurred_at": f"2026-12-29T09:28:{second:02}+00:00",
        "payload": {},
    }
    append_record(trace, record | fields)


def test_missed_events_reach_the_store_in_order(trace: Path, store: _Store) -> None:
    """The loop's next event after an outage brings the loop's and the deliveries' missed ones along."""
    sink = loop_event_sink()
    sink("loop.picked", {"external_id": "7", "title": "Seven"})
    assert store.kinds() == ["loop.picked"]

    store.transactions_left = 0
    sink("loop.waiting", {"external_id": "7"})
    _delivery_event(trace, "session.started", 1)
    _delivery_event(trace, "task.progress", 2, occurred_at=None)
    _delivery_event(trace, "task.progress", 3, occurred_at="yesterday")
    _delivery_event(trace, "commit.made", 4)
    assert store.kinds() == ["loop.picked"]

    store.down, store.transactions_left = False, None
    sink("loop.delivered", {"external_id": "7"})

    assert store.kinds() == [
        "loop.picked",
        "loop.waiting",
        "session.started",
        "commit.made",
        "loop.delivered",
    ]
    attempt = store.get_attempt("a-7")
    assert attempt is not None
    assert attempt.task_id == "t-GH-7"


def test_catching_up_twice_adds_nothing(trace: Path, store: _Store) -> None:
    """Neither a second look, a restarted loop nor a lost mark stores an event again."""
    store.down = True
    loop_event_sink()("loop.picked", {"external_id": "7"})
    _delivery_event(trace, "session.started", 1)

    store.down = False
    restarted = loop_event_sink()
    restarted("loop.waiting", {"external_id": "7"})
    restarted("loop.waiting", {"external_id": "7"})
    expected = ["loop.picked", "session.started", "loop.waiting", "loop.waiting"]
    assert store.kinds() == expected

    loop_event_sink()("loop.idle", {})
    assert store.kinds() == [*expected, "loop.idle"]

    catch_up.mark_path(trace).write_text("not a number", encoding="utf-8")
    loop_event_sink()("loop.stopped", {})
    assert store.kinds() == [*expected, "loop.idle", "loop.stopped"]


def test_a_second_outage_leaves_the_rest_for_later(
    trace: Path, store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store lost halfway keeps what it got; the loop goes on, and the rest follows in order."""
    monkeypatch.setattr(catch_up, "BATCH_LINES", 2)
    sink = loop_event_sink()
    store.down = True
    missed = [f"step.{number}" for number in range(5)]
    for number, kind in enumerate(missed):
        _delivery_event(trace, kind, number)

    store.down, store.transactions_left = False, 1
    sink("loop.waiting", {})
    assert store.kinds() == missed[:2]
    sink("loop.idle", {})
    assert store.kinds() == missed[:2]

    store.down, store.transactions_left = False, None
    sink("loop.delivered", {})
    assert store.kinds() == [*missed, "loop.waiting", "loop.idle", "loop.delivered"]


def test_history_before_the_first_start_is_left_to_the_command(trace: Path, store: _Store) -> None:
    """A loop with no mark starts at the trace's end, so an old, long trace never holds it up."""
    _delivery_event(trace, "session.started", 1)
    loop_event_sink()("loop.idle", {})
    assert store.kinds() == ["loop.idle"]


def test_one_refused_event_never_keeps_the_later_ones_out(trace: Path, store: _Store) -> None:
    """A value the database can never hold is skipped alone."""
    sink = loop_event_sink()
    store.refused = "bad.value"
    _delivery_event(trace, "session.started", 1)
    _delivery_event(trace, "bad.value", 2)
    sink("loop.idle", {})
    assert store.kinds() == ["session.started", "loop.idle"]


def test_a_half_written_line_waits_until_it_is_whole(trace: Path, store: _Store) -> None:
    """The mark never passes a line another process is still writing."""
    writer = catch_up.loop_store_sink(trace)
    _delivery_event(trace, "session.started", 1)
    whole = trace.read_text(encoding="utf-8")
    trace.write_text(whole[:30], encoding="utf-8")
    writer({})
    assert store.kinds() == []
    trace.write_text(whole, encoding="utf-8")
    writer({})
    assert store.kinds() == ["session.started"]


def test_a_cut_trace_is_read_from_its_start(trace: Path, store: _Store) -> None:
    """A trace shorter than the mark was replaced, so its events are offered from the top."""
    sink = loop_event_sink()
    sink("loop.picked", {"title": "a long title, so that the next trace is shorter" * 9})
    trace.write_text("", encoding="utf-8")
    sink("loop.idle", {})
    assert store.kinds() == ["loop.picked", "loop.idle"]


def test_a_failed_store_is_left_alone_for_a_while(trace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An outage costs one try for each waiting time, not one for each event."""
    now, tries = [100.0], []
    monkeypatch.setattr(catch_up, "RETRY_AFTER_S", 30.0)

    def closed() -> None:
        tries.append(now[0])

    writer = catch_up.CatchUp(trace, closed, clock=lambda: now[0]).write
    trace.touch()
    for moment in (100.0, 110.0, 129.0, 130.0):
        now[0] = moment
        writer({})
    assert tries == [100.0, 130.0]


def test_an_event_that_comes_while_another_is_written_is_stored_too(trace: Path) -> None:
    """The one writer looks again when somebody asked meanwhile, and nobody waits for it."""
    store = _Store()
    asked: list[Callable[[dict[str, object]], None]] = []

    def opened() -> _Store:
        # Asking while the writer is busy returns at once; a waiting lock would hang here.
        asked[0]({})
        return store

    writer = catch_up.CatchUp(trace, opened)
    asked.append(writer.write)
    _delivery_event(trace, "session.started", 1)
    writer.write({})
    assert store.kinds() == ["session.started"]


def test_a_real_database_gets_the_missed_events_once(
    trace: Path, pg_test_dsn: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Against PostgreSQL: a closed connection, a zero byte and a repeat all end in one ordered history."""
    if pg_test_dsn is None:
        pytest.skip("PostgreSQL is not reachable; skipping the real-store evidence")
    connections = [psycopg.connect(pg_test_dsn) for _ in range(2)]
    stores = [PostgresStore(connection) for connection in connections]
    _pg.wipe_connection(connections[0], expected=_pg.dbname_of(pg_test_dsn))
    waiting = list(stores)
    monkeypatch.setattr(catch_up, "open_hub_store", lambda: waiting.pop(0))
    try:
        sink = loop_event_sink()
        sink("loop.picked", {"external_id": "7"})
        connections[0].close()
        sink("loop.waiting", {"external_id": "7"})
        _delivery_event(trace, "bad.value", 1, payload={"text": "a\x00b"})
        _delivery_event(trace, "session.started", 2)
        sink("loop.delivered", {"external_id": "7"})
        catch_up.mark_path(trace).write_text("0", encoding="utf-8")
        waiting.append(stores[1])
        loop_event_sink()("loop.idle", {})
        kinds = [event.event_type for event in stores[1].all_events()]
        assert kinds == ["loop.picked", "loop.waiting", "session.started", "loop.delivered", "loop.idle"]
        assert len(trace.read_text(encoding="utf-8").splitlines()) == len(kinds) + 1
        assert json.loads(trace.read_text(encoding="utf-8").splitlines()[2])["event_type"] == "bad.value"
    finally:
        for connection in connections:
            connection.close()
