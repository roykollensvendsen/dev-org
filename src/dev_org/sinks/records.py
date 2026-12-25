"""Journal records from loop, delivery and merge events (slice S8, issue #1935).

The loop and the deliveries journal in the follow vocabulary; this module
turns each event into the log page's catalogue record, and appends it to the
log store, the follow trace and the durable store. Every write is
best-effort: a failed journal write never fails the loop or the delivery.
"""

from __future__ import annotations

import contextlib
import re
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

import psycopg

from dev_org import hub_log, settings
from dev_org.core.log import FileLogStore, LogError, LogRecord
from dev_org.follow.trace import _event_from_trace
from dev_org.profile import hub_credentialed, require_hub_dsn
from dev_org.sinks.record_builders import RECORD_BUILDERS, FollowedEvent
from dev_org.state import AttemptStore, EventStore, TaskStore, trace_file
from dev_org.state.models import Attempt, Task
from dev_org.state.pg.pg_store import PostgresStore

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable


def trace_path() -> pathlib.Path:
    """The loop's own trace file, read from the config folder at call time."""
    return settings.CONFIG_DIR / "follow.jsonl"


def log_store(place: str | pathlib.Path | None = None) -> FileLogStore:
    """The one log store, from the one log setting (LOG-R2, LOG-R9).

    This composition root (ADR-DEV-013) chooses the concrete store: the
    core contract in :mod:`dev_org.core.log` knows the record shape, the
    closed catalogue and the order, never where the store lives. The
    place comes from ``place``, else the ``DEVORG_LOG_DIR`` setting,
    else the operator default; a ``[log] copy`` setting copies it (t-GH-913).
    A test writer is refused at the operator's place by the store itself.
    """
    return hub_log.log_store(place)


def _issue_from_task(task_id: str) -> int | None:
    """The issue number a ``t-GH-<n>`` task id names, or None."""
    match = re.match(r"^t-GH-(\d+)$", task_id.strip())
    return int(match[1]) if match else None


def record_moment(value: object) -> datetime | None:
    """One trace record's ``occurred_at`` as a datetime, or None."""
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except TypeError, ValueError:
        return None


def log_record_for(record: dict[str, object]) -> LogRecord | None:
    """One followed event as the log page's catalogue event, or None to leave out.

    The loop and the deliveries journal in the follow vocabulary; the log page
    reads its own closed catalogue (LOG-R3). This translates one followed
    event into that catalogue's shape, filling only what the event carried and
    leaving the fields it did not learn as null, never guessed (LOG-R6). An
    event with no catalogue equivalent (a progress row, a lookalike dev-org
    bookkeeping event) is left out: the log gives a step no line for its
    progress (LOG-R16), and these events stay in the trace and the durable
    store that other readers use. ``None`` leaves the event out. Each event
    name has one small builder in :data:`RECORD_BUILDERS` (issue #2529).
    """
    builder = RECORD_BUILDERS.get(str(record.get("event_type") or ""))
    if builder is None:
        return None
    raw_payload = record.get("payload")
    event = FollowedEvent(
        record=record,
        payload=raw_payload if isinstance(raw_payload, dict) else {},
        issue=_issue_from_task(str(record.get("task_id") or "")),
        at=record_moment(record.get("occurred_at")),
    )
    return builder(event)


def log_store_writer() -> Callable[[dict[str, object]], None]:
    """A best-effort writer that appends followed events to the log store.

    This is how `dev-org log` comes to show the live work (t-GH-726): the loop
    and the deliveries journal in the follow vocabulary, and this writer
    translates each into the log page's catalogue event and stores it, so the
    ``log`` command reads the same events as ``follow``. A record that has no
    catalogue equivalent (a progress row) or that the catalogue refuses is
    dropped silently, exactly as a failed trace or durable write never fails
    the loop or the delivery (A28).
    """
    store = log_store()

    def writer(record: dict[str, object]) -> None:
        try:
            translated = log_record_for(record)
        except LogError:
            return
        if translated is None:
            return
        try:
            store.append(translated)
        except LogError:
            return

    return writer


def delivery_event_sink(
    durable: Callable[[dict[str, object]], None] | None = None,
    trace: pathlib.Path | None = None,
) -> Callable[[dict[str, object]], None]:
    """A best-effort observation writer for the delivery runner's events (t-GH-459).

    The runner journals its preservation and reuse of an aborted attempt's work
    (``attempt.preserved`` / ``attempt.reused``) through this sink, appending
    each record to the same ``follow.jsonl`` the loop and engine already write,
    so a preserved-and-reused delivery is observable in the follow trace. The
    records carry the runner's own ``task_id``/``attempt_id``, shaped exactly
    like the engine's, so they merge into one work-view row. The same record is
    also appended to the durable store (the authoritative event sink), so the
    runner's own events feed the durable log continuously and never wait for a
    ``reconstruct`` (t-GH-619). ``durable`` is an optional already-built durable
    appender shared with the engine so a delivery does not open extra
    connections; when omitted the sink builds its own best-effort one. The sink
    is best-effort: a trace or durable write failure never fails the delivery.
    ``trace`` is the follow trace the caller chose, else the settings' one.
    """
    trace = settings.CONFIG_DIR / "follow.jsonl" if trace is None else trace
    durable = durable_event_sink() if durable is None else durable
    log = log_store_writer()

    def sink(record: dict[str, object]) -> None:
        try:
            trace_file.append_record(trace, record)  # under the trace's lock (issue #2076)
        except OSError:
            return
        # The same event reaches the log store `dev-org log` reads, so the log
        # page shows the delivery's live work (t-GH-726); best-effort.
        log(record)
        if durable is not None:
            # A durable-log write never fails the delivery.
            with contextlib.suppress(Exception):
                durable(record)

    return sink


def durable_event_sink() -> Callable[[dict[str, object]], None] | None:
    """A sink that appends each observed event to the durable log (#90).

    Best-effort and silent: if PostgreSQL is unreachable, events go only to
    the JSONL trace and the delivery continues. The sink returns None (no
    durable write) when the database cannot be reached, so the caller never
    depends on it.

    Direct durable-store reach is hub-only (issue #211): without believable hub
    credentials no durable sink is built — event payloads fall back to the
    trace alone.
    """
    if not hub_credentialed():
        return None
    conn = None
    # No durable log reachable leaves the sink unbuilt.
    with contextlib.suppress(Exception):
        conn = psycopg.connect(require_hub_dsn())
    if conn is None:
        return None
    return event_store_sink(PostgresStore(conn))


class EventRecordStore(TaskStore, AttemptStore, EventStore, Protocol):
    """The issues, the attempts at them and the event log, and nothing else.

    This is all the durable sink writes to (issue #4198): any store, or a
    stand-in, that offers exactly these three small contracts will do.
    """


def event_store_sink(store: EventRecordStore) -> Callable[[dict[str, object]], None]:
    """A best-effort sink that appends each followed event to ``store``.

    It first makes sure the event's issue and attempt are saved, then appends
    the event; a failed write is swallowed, so it never fails the delivery.
    """

    def sink(record: dict[str, object]) -> None:
        # A durable-log write never fails the delivery.
        with contextlib.suppress(Exception):
            task_id = str(record.get("task_id") or "")
            attempt_id = str(record.get("attempt_id") or "")
            if task_id:
                ensure_task_and_attempt(store, record, task_id, attempt_id)
            store.append_event(_event_from_trace(record, task_id=task_id, attempt_id=attempt_id))

    return sink


class TaskAttemptStore(TaskStore, AttemptStore, Protocol):
    """The issues and the attempts at them, and nothing else.

    This is what a saved event's guard reads to make sure its issue and its
    attempt exist first. It is the two small contracts put together, so a
    caller may hand either real store or a stand-in that offers exactly these
    operations (issue #3065).
    """


def ensure_task_and_attempt(
    store: TaskAttemptStore, record: dict[str, object], task_id: str, attempt_id: str
) -> None:
    """Save the task, and the attempt the record names, if the store lacks them.

    The event is attributed to the run identity the record names (issue #193),
    so the durable log keeps each attempt's history separate from the task's
    other attempts; an event with no attempt stays task-scoped.
    """
    if store.get_task(task_id) is None:
        store.save_task(
            Task(
                id=task_id,
                organization_id=str(record.get("organization_id") or ""),
                project_id=str(record.get("project_id") or ""),
                title=str(record.get("title") or task_id),
            )
        )
    if attempt_id and store.get_attempt(attempt_id) is None:
        store.save_attempt(Attempt(id=attempt_id, task_id=task_id, status="running"))
