"""Fills the durable store with the trace events it missed while it was down (issue #5620).

Every event reaches the follow trace first, so the trace is the whole history.
The loop's writer keeps a mark beside the trace: every event before the mark
has been offered to the store. Each loop event adds what lies after the mark,
oldest first, and moves the mark only once the store has saved it. An outage
therefore needs no detecting: the mark stands still until the store answers.
"""

from __future__ import annotations

import contextlib
import json
import os
import threading
import time
from itertools import islice
from typing import TYPE_CHECKING, Protocol

from dev_org.foundation.state.store import AttemptStore, TaskStore
from dev_org.foundation.state.trace_event import event_from_trace
from dev_org.service.hosts.hub_store import REFUSED_VALUE, UNREACHABLE, open_hub_store
from dev_org.service.journal.sinks.records import ensure_task_and_attempt, record_moment

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Iterable
    from contextlib import AbstractContextManager

    from dev_org.foundation.state.models import Event

#: The trace lines written in one transaction.
BATCH_LINES = 500
#: The most batches one loop event writes, so a long outage never holds the loop for long.
BATCHES_AT_ONCE = 20
#: The seconds to leave a failed store alone, so an outage does not slow every loop event.
RETRY_AFTER_S = 30.0


class CatchUpStore(TaskStore, AttemptStore, Protocol):
    """The issues, the attempts, and an event log that skips what it already holds."""

    def atomic(self) -> AbstractContextManager[None]:
        """One transaction: everything written inside lands together, or not at all."""
        ...

    def reconstruct_events(self, events: list[Event]) -> int:
        """Append the events the log lacks; return how many were added."""
        ...


def counted_event(record: dict[str, object]) -> Event | None:
    """The event of a record that names both a task and a time, else None.

    A record without them is an observation or a test journal, so it is never
    mirrored into the durable store (t-GH-617). The event keeps the run its
    record names, so each attempt's history stays its own (issue #193).
    """
    if record.get("task_id") is None or record_moment(record.get("occurred_at")) is None:
        return None
    return event_from_trace(
        record, task_id=str(record["task_id"] or ""), attempt_id=str(record.get("attempt_id") or "")
    )


def events_that_count(records: Iterable[dict[str, object]]) -> list[Event]:
    """The events of the records that belong in the durable store, in the same order."""
    return [event for event in map(counted_event, records) if event is not None]


def mark_path(trace: pathlib.Path) -> pathlib.Path:
    """The file that holds how many bytes of ``trace`` the store has been offered."""
    return trace.with_name(trace.name + ".stored")


class CatchUp:
    """Adds the trace's events after the mark to the store, and moves the mark.

    ``open_store`` opens the store, or gives None when it cannot be reached.
    """

    def __init__(
        self,
        trace: pathlib.Path,
        open_store: Callable[[], CatchUpStore | None],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Start at the kept mark; without one, at the trace's end.

        Older history is ``dev-org reconstruct``'s job: the trace can hold a
        million lines, and the loop must not read them all at its first start.
        """
        self._trace = trace
        self._open_store = open_store
        self._clock = clock
        self._store: CatchUpStore | None = None
        self._closed_until = 0.0
        self._asked = False
        self._busy = threading.Lock()
        self._mark = self._first_mark()

    def write(self, _record: dict[str, object]) -> None:
        """Save what is missing, the given record included: the trace already holds it.

        Several deliveries' threads may call at once. One of them writes and
        the others go on; the writer looks again when somebody asked meanwhile.
        """
        self._asked = True
        while self._asked and self._busy.acquire(blocking=False):
            try:
                self._asked = False
                self._add_missing()
            finally:
                self._busy.release()

    def _add_missing(self) -> None:
        """Write batch by batch to the trace's end; a failing store leaves the rest for later."""
        if self._clock() < self._closed_until:
            return
        try:
            store = self._opened()
            for _ in range(BATCHES_AT_ONCE):
                records, end = self._next_batch()
                if end == self._mark:
                    return
                _add_batch(store, records)
                self._move_mark(end)
        except UNREACHABLE:
            self._store = None  # a broken connection is never used again
            self._closed_until = self._clock() + RETRY_AFTER_S

    def _opened(self) -> CatchUpStore:
        """The open store, opened first when needed; an error when it cannot be reached."""
        if self._store is None:
            self._store = self._open_store()
        if self._store is None:
            message = "the durable store cannot be reached"
            raise ConnectionError(message)
        return self._store

    def _next_batch(self) -> tuple[list[dict[str, object]], int]:
        """The records of the next whole lines, and where they end; a half-written line waits."""
        if self._trace.stat().st_size < self._mark:
            self._mark = 0  # the trace was cut or replaced, and what is stored is skipped
        with self._trace.open("rb") as handle:
            handle.seek(self._mark)
            lines = [line for line in islice(handle, BATCH_LINES) if line.endswith(b"\n")]
        return _records(lines), self._mark + sum(map(len, lines))

    def _first_mark(self) -> int:
        """The kept mark, the trace's end when none is kept, or 0 when it cannot be read."""
        try:
            return int(mark_path(self._trace).read_text(encoding="utf-8"))
        except FileNotFoundError:
            end = self._trace.stat().st_size if self._trace.exists() else 0
            self._move_mark(end)
            return end
        except OSError, ValueError:
            return 0

    def _move_mark(self, end: int) -> None:
        """Move the mark and keep it; one that cannot be kept only means a second offer later."""
        self._mark = end
        path = mark_path(self._trace)
        fresh = path.with_name(f"{path.name}.{os.getpid()}")
        with contextlib.suppress(OSError):
            fresh.write_text(str(end), encoding="utf-8")
            fresh.replace(path)


def _records(lines: list[bytes]) -> list[dict[str, object]]:
    """The records the trace lines hold; a line that is no record is skipped."""
    records = []
    for line in lines:
        with contextlib.suppress(ValueError):
            record = json.loads(line)
            if isinstance(record, dict):
                records.append(record)
    return records


def _add_batch(store: CatchUpStore, records: list[dict[str, object]]) -> None:
    """Add the records together, or one by one when the store refuses a value among them.

    A value the database can never hold is skipped alone: tried again, it
    would keep every later event out for good.
    """
    try:
        _add(store, records)
    except REFUSED_VALUE:
        for record in records:
            with contextlib.suppress(*REFUSED_VALUE):
                _add(store, [record])


def _add(store: CatchUpStore, records: list[dict[str, object]]) -> None:
    """Add the records' missing events, with their issues and attempts, in one transaction."""
    counted = [(record, event) for record in records if (event := counted_event(record)) is not None]
    owners = {(event.task_id, event.attempt_id or ""): record for record, event in counted if event.task_id}
    with store.atomic():
        for (task_id, attempt_id), record in owners.items():
            ensure_task_and_attempt(store, record, task_id, attempt_id)
        store.reconstruct_events([event for _, event in counted])


def loop_store_sink(trace: pathlib.Path) -> Callable[[dict[str, object]], None]:
    """The running loop's writer to the durable store, which also fills what the store missed.

    It opens the store when an event comes, never now, so a loop that starts
    during an outage writes as soon as the store answers.
    """
    return CatchUp(trace, open_hub_store).write
