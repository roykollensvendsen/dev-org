"""The recovery trace a follow view falls back on, read into events.

The trace is the JSONL copy of the event stream kept beside the durable log
(t-GH-614). These helpers read it whole or from where they stopped, and turn
its records into the tasks, attempts and events the work view reads.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

from dev_org.foundation.state.models import Attempt, Task
from dev_org.foundation.state.store import AttemptStore, EventStore, TaskStore
from dev_org.foundation.state.trace_event import event_from_trace
from dev_org.foundation.state.trace_records import kind_index

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Collection, Iterator, Mapping


class TraceRecords(TaskStore, AttemptStore, EventStore, Protocol):
    """The issues, attempts and events a trace is loaded into, and nothing else."""


def iter_trace(path: pathlib.Path) -> Iterator[dict[str, object]]:
    """Each readable record of the trace, one line at a time, keeping none of them (issue #6664).

    The trace passes 600 MB; a reader that needs only some records filters this
    stream instead of holding the whole file and every record it parsed.
    """
    try:
        with path.open("rb") as lines:
            for line in lines:
                record = parse_line(line)
                if record is not None:
                    yield record
    except OSError:
        return


def parse_line(line: bytes) -> dict[str, object] | None:
    """The record one trace line holds, or None for a line that does not parse to one."""
    try:
        record = json.loads(line.decode("utf-8", errors="replace"))
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def iter_kinds(path: pathlib.Path, kinds: Collection[str]) -> Iterator[dict[str, object]]:
    """Each record of the trace whose event type is one of ``kinds``, streamed (issue #6718).

    The lines come from the index kept beside the trace (issue #6750), so only
    what the trace gained since the last call is scanned; the indexed lines are
    read by seeking to them. A last line not yet ended is read as it stands.
    The type is read from ``event_type``, or ``type`` on an older record.
    """
    names = frozenset(kinds)
    offsets, end = kind_index.kind_offsets(path, names)
    try:
        with path.open("rb") as lines:
            for offset in offsets:
                lines.seek(offset)
                record = parse_line(lines.readline())
                if record is not None:
                    yield record
            lines.seek(end)
            last = parse_line(lines.read())
    except OSError:
        return
    if last is not None and (last.get("event_type") or last.get("type")) in names:
        yield last


def records_of(path: pathlib.Path, kinds: Collection[str]) -> list[dict[str, object]]:
    """The trace records of the event types in ``kinds``, in the order written."""
    return list(iter_kinds(path, kinds))


def records_naming(path: pathlib.Path, text: str) -> list[dict[str, object]]:
    """The trace records whose line holds ``text``, such as one issue's number, in the order written.

    A line without it is passed over unparsed, so only the few records a reader
    of one issue needs are ever held (issue #6718).
    """
    needle = text.encode()
    try:
        with path.open("rb") as lines:
            found = (parse_line(line) for line in lines if needle in line)
            return [record for record in found if record is not None]
    except OSError:
        return []


def has_records(path: pathlib.Path) -> bool:
    """Whether the trace holds a readable record; it reads no further than the first one."""
    return next(iter_trace(path), None) is not None


def read_trace(path: pathlib.Path) -> list[Mapping[str, object]]:
    """Every readable event of the trace, for a test only: no command may hold the whole trace."""
    return list(iter_trace(path))


def read_trace_records(trace: pathlib.Path) -> list[dict[str, object]]:
    """Every well-formed record of the trace, for a test only: no command may hold the whole trace."""
    return list(iter_trace(trace))


@dataclasses.dataclass
class RawTraceTail:
    """Read an appended JSONL trace only from where it stopped (t-GH-769).

    A refresh that keeps running as one process must not re-read the whole
    (147k-line) trace every round: this reads just the bytes appended since
    the last read — ``seek`` to the remembered offset, read to the end, parse
    the new lines — and advances the offset to the new end. On the first read,
    or after the file shrank (rotated or reset), the offset is taken back to
    the start so the view seeds itself once and then only reads what is new
    from the next round. Nothing here re-reads a line it already saw.

    It hands back the records as they were written; ``TraceTail`` in
    ``trace_tail`` turns them into log records.
    """

    path: pathlib.Path
    offset: int | None = None

    def read(self) -> list[dict[str, object]]:
        """The trace records appended since the last read; advances the offset.

        Empty on a missing or unreadable trace. The first read (or one after a
        rotated, smaller trace) covers the whole file to seed the view; every
        later read returns only the newly appended lines.
        """
        try:
            size = self.path.stat().st_size
        except OSError:
            return []
        if self.offset is None or self.offset > size:
            self.offset = 0
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                handle.seek(self.offset)
                chunk = handle.read()
                self.offset = handle.tell()
        except OSError:
            return []
        records: list[dict[str, object]] = []
        for line in chunk.splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                records.append(record)
        return records


def load_trace(trace: pathlib.Path, store: TraceRecords) -> int:
    """Load every JSON line of the trace into the store; return the count.

    A line carrying task/progress data becomes a Task (if new) and an
    Attempt (if new) plus one Event, so the work view has the objects it
    reads (section 8.2). Malformed or unknown lines are skipped, never
    treated as a fabricated result.
    """
    return sum(_ingest_trace_record(record, store) for record in iter_trace(trace))


def _ingest_trace_record(record: dict[str, object], store: TraceRecords) -> int:
    """Load one trace record into the store; 1 when it added an event.

    A record with no event type is never misread as ``task.progress`` (LOG-R3,
    LOG-R33): it is skipped whole, so a view draws no state from it and a known
    event after it still reads.
    """
    event_type = record.get("event_type")
    if not isinstance(event_type, str) or not event_type:
        return 0
    task_id = str(record.get("task_id") or "")
    if not task_id:
        return 0
    if store.get_task(task_id) is None:
        store.save_task(_task_from_trace(record, task_id))
    attempt_id = _attempt_of_record(record, task_id, store)
    event = event_from_trace(record, task_id=task_id, attempt_id=attempt_id)
    store.append_event(event)
    if event.event_type in _DELIVERY_ENDS:
        _close_attempts(store, task_id, event.occurred_at)
    return 1


def _task_from_trace(record: dict[str, object], task_id: str) -> Task:
    """The Task a trace record belongs to, with the scope the record carries; nothing is invented."""
    return Task(
        id=task_id,
        organization_id=str(record.get("organization_id") or ""),
        project_id=str(record.get("project_id") or ""),
        title=str(record.get("title") or task_id),
        priority="P2",
    )


def _attempt_of_record(record: dict[str, object], task_id: str, store: AttemptStore) -> str:
    """The id of the attempt a trace record belongs to, saved as running when it is new.

    A record that names its own run (issue #193) gets that run's own attempt
    row, so a retry or restart does not overwrite an earlier attempt's history.
    """
    named = record.get("attempt_id")
    if not isinstance(named, str) or not named:
        return _latest_attempt(task_id, store)
    if store.get_attempt(named) is None:
        store.save_attempt(Attempt(id=named, task_id=task_id, status="running"))
    return named


def _latest_attempt(task_id: str, store: AttemptStore) -> str:
    """The attempt a record without one joins (a loop summary or a legacy line).

    That is the task's most recent attempt, else a new one named after the task.
    """
    existing = store.attempts_for_task(task_id)
    if existing:
        return existing[-1].id
    attempt_id = f"a-{task_id}"
    store.save_attempt(Attempt(id=attempt_id, task_id=task_id, status="running"))
    return attempt_id


#: The records that end a delivery; after one, no attempt of it is running (issue #1600).
_DELIVERY_ENDS = ("delivery.ended", "loop.delivered")


def _close_attempts(store: AttemptStore, task_id: str, ended_at: datetime) -> None:
    """Mark the ended delivery's running attempts completed, so a later skip folds into a closed row.

    The pick's own attempt-less record opened a task-scoped attempt too; the end closes it as well.
    """
    for attempt in store.attempts_for_task(task_id):
        if attempt.status == "running":
            store.save_attempt(attempt.model_copy(update={"status": "completed", "ended_at": ended_at}))


def _parse_ts(value: object) -> datetime:
    """A datetime from an ISO string the trace wrote (UTC)."""
    return datetime.fromisoformat(str(value))
