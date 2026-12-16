"""The log store: one record shape, one closed catalogue, one order.

The log is the only record of what dev-org did (LOG-R1). This package owns
the contract every writer and every view shares, and re-exports it whole:

- :mod:`dev_org.core.log.schema` holds :class:`LogRecord`, the one
  ``dev-org.event.v1`` shape (LOG-R2), and :func:`make_record`, which checks
  an event against the closed catalogue (LOG-R3). A name outside it cannot
  be written; :meth:`FileLogStore.append` refuses it again at the store gate.
- :mod:`dev_org.core.log.usage` holds the ``used:`` and ``usage:`` lines
  (LOG-R23, LOG-R24) and the measured work of one delivery.
- :class:`FileLogStore` numbers each event as it arrives (``seq``) and
  reads oldest first, newest last (LOG-R4). While the store file cannot
  be written, the event is kept in the same shape in ``kept.jsonl``,
  with ``seq`` and ``recorded_at`` null, and :meth:`FileLogStore.flush_kept`
  writes the kept events in order before anything new (LOG-R2).
- The store survives a torn write (LOG-R32): :meth:`FileLogStore.append`
  writes each event in one atomic ``write`` and, before appending, heals
  a torn tail a previous kill left (a partial line with no trailing
  newline), so the trace always ends with a whole line. A reader that
  meets a torn tail skips it once, warns, and reads the rest; the loop
  round never stops on it.

Readers are the tolerant side (LOG-R22): :meth:`LogRecord.from_dict`
accepts a field, an event or a code it does not know, preserves it, and
never drops the record. An unknown event reads with the word
``unknown event`` and its name as the text (LOG-R3).

The store's place comes from one setting, ``DEVORG_LOG_DIR``, or from the
operator default under the state folder; the composition root in
``dev_org.service`` chooses the concrete store (ADR-DEV-012). No message
raised here prints the store's address. While running under a test, a
writer refuses to write when either place is the operator's (LOG-R9).

This module is core policy, not an engine or board adapter: it talks only
to dev-org's own log files. :class:`LoopLog` is the loop's writer (LOG-R5,
LOG-R6, LOG-R7): it opens every start it writes and closes it again, writes
``idle`` when a look starts nothing, writes one ``QUIET`` per silent attempt,
and refuses a record that claims more than the engine stated. The printed
page (slice 3) builds on the same contract.
"""

from __future__ import annotations

import dataclasses
import fcntl
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.log.schema import (
    CLAIMED_FIELDS,
    ENGINE_SOURCED,
    EVENT_TYPES,
    IDLE_REPEAT_S,
    KEPT_FILENAME,
    LOG_DIR_ENV,
    OPERATOR_LOG_MESSAGE,
    PAUSE_WORDS,
    QUIET_S,
    SCHEMA,
    SOURCE_VALUES,
    STORE_FILENAME,
    InvalidRecordError,
    LogError,
    LogRecord,
    OperatorLogWriteRefusedError,
    UnknownEventError,
    _format_ts,
    _invalid,
    _is_int,
    _log_fail,
    _validate_envelope,
    idle_words,
    make_record,
    pause_words,
    stop_words,
    validate_record,
    word_for,
)
from dev_org.core.log.usage import (
    DeliveryDiff,
    DeliveryWork,
    delivery_work_line,
    format_duration,
    format_money,
    format_tokens,
    journal_session_usage,
    measure_delivery_work,
    usage_line,
    used_line,
)
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence


def operator_place(env: Mapping[str, str] | None = None) -> Path:
    """The operator's log folder: the default when no setting names a place.

    It is fixed by the home folder, not by the log setting or by
    ``XDG_STATE_HOME`` (a test moves those, and the refusal of LOG-R9 must
    keep naming the real place). Only ``DEVORG_STATE_DIR`` moves it (#647):
    a delivery attempt's checks run with their own dev-org home, and there
    the attempt's sandbox is the whole of dev-org's world.
    """
    del env  # the operator's place is fixed by the home folder, not the setting
    named = os.environ.get(forms.STATE_DIR_ENV, "").strip()
    if named:
        return forms.log_dir(Path(named).expanduser())
    return Path.home() / ".local" / "state" / "dev-org" / "log"


def _torn_tail_decode(data: bytes) -> str:
    """One trace's text with a torn tail decoded leniently (LOG-R32).

    A kill mid-append can split one multibyte character across the tail. The
    good prefix — every complete line, up to the last newline — decodes
    strictly, and only the final fragment without a trailing newline is
    decoded with replacement, so a torn tail never reads as a corrupt
    mid-file line. When the good prefix itself does not decode, the text is
    genuinely corrupt and the underlying :class:`UnicodeDecodeError` stands.
    """
    if data.endswith(b"\n"):
        return data.decode("utf-8", errors="strict")
    newline_at = data.rfind(b"\n")
    if newline_at == -1:
        return data.decode("utf-8", errors="replace")
    head = data[: newline_at + 1].decode("utf-8", errors="strict")
    tail = data[newline_at + 1 :].decode("utf-8", errors="replace")
    return head + tail


class FileLogStore:
    """The log store on disk: one file, numbered as events arrive (LOG-R4).

    The store file holds one record per line. ``append`` validates the
    record against the catalogue, numbers it with the next ``seq`` and
    stamps ``recorded_at``; reads come back oldest first. When the store
    file cannot be written, the event is kept in ``kept.jsonl`` in the
    same shape instead (LOG-R2).

    The store survives a torn write (LOG-R32, t-GH-440). ``append`` writes
    the whole line in one ``write``, so a kill either leaves the record or
    leaves at most a partial line with no trailing newline at the tail;
    and before writing it first heals any such torn tail a previous kill
    left, so the trace always ends with a whole, parseable line. A reader
    that meets a torn tail in a file it reads skips it once (reading only,
    never removing it), fills :attr:`torn_tail_dropped`, and goes on.
    """

    def __init__(
        self,
        place: str | Path | None = None,
        *,
        under_test: bool | None = None,
        env: Mapping[str, str] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """Bind the store to ``place``, the one setting, or the operator default.

        ``clock`` is the program's time source (the GEN-R44 clock seam):
        when given, the store stamps ``recorded_at`` from it and never
        reads the real clock, so a test that moves the clock moves every
        time the store writes. With no clock, the store stamps the real
        time, as it always has.
        """
        env_map = os.environ if env is None else env
        configured = str(place) if place is not None else env_map.get(LOG_DIR_ENV)
        self.place = Path(configured).expanduser() if configured else operator_place()
        self._under_test = ("PYTEST_CURRENT_TEST" in env_map) if under_test is None else under_test
        self._clock = clock
        #: Whether the most recent read of a trace file skipped a torn tail.
        self.torn_tail_dropped = False

    @property
    def store_path(self) -> Path:
        """The file every written event reaches."""
        return self.place / STORE_FILENAME

    @property
    def kept_path(self) -> Path:
        """The file events are kept in while the store cannot be written."""
        return self.place / KEPT_FILENAME

    def append(self, record: LogRecord) -> LogRecord:
        """Validate and store one record; the store numbers it as it arrives.

        Returns the stored record with its ``seq`` and ``recorded_at``.
        While the store cannot be written, the event is kept instead,
        with both null, and that kept record is returned (LOG-R2).
        """
        self._refuse_operator_place_under_test()
        _validate_envelope(record)
        try:
            return self._write_to_store(record)
        except OSError:
            kept = dataclasses.replace(record, seq=None, recorded_at=None)
            try:
                self._append_line(self.kept_path, kept)
            except OSError:
                _log_fail("the log store cannot be written and the kept copy cannot be written either")
            return kept

    def read_all(self) -> list[LogRecord]:
        """Every stored record, oldest first and newest last, in ``seq`` order.

        ``torn_tail_dropped`` is reset to False before the read and set True
        when the read skipped a torn tail (LOG-R32), so the caller warns once.
        """
        self.torn_tail_dropped = False
        records = self._read_records(self.store_path)
        records.sort(key=lambda record: (record.seq is None, record.seq or 0))
        return records

    def kept_records(self) -> list[LogRecord]:
        """Every kept record, in the order the events were kept."""
        return self._read_records(self.kept_path)

    def flush_kept(self) -> int:
        """Write kept events to the store in order, then empty the kept file.

        Returns how many kept events were written. Writing stops at the
        first event the store still refuses; it and the rest stay kept.
        """
        self._refuse_operator_place_under_test()
        kept = self.kept_records()
        written = 0
        for record in kept:
            try:
                _validate_envelope(record)
                self._write_to_store(record)
            except LogError, OSError:
                break
            written += 1
        remaining = kept[written:]
        try:
            self.place.mkdir(parents=True, exist_ok=True)
            self.kept_path.write_text(
                "".join(f"{record.to_json_line()}\n" for record in remaining),
                encoding="utf-8",
            )
        except OSError:
            _log_fail("the kept events cannot be rewritten after a flush")
        return written

    def _refuse_operator_place_under_test(self) -> None:
        """Refuse a test-running writer at the operator's place (LOG-R9, LOG-E6)."""
        if not self._under_test:
            return
        operator = operator_place()
        if self.place.resolve(strict=False) == operator.resolve(strict=False):
            raise OperatorLogWriteRefusedError(OPERATOR_LOG_MESSAGE)
        if self.store_path.resolve(strict=False) == (operator / STORE_FILENAME).resolve(strict=False):
            raise OperatorLogWriteRefusedError(OPERATOR_LOG_MESSAGE)
        if self.kept_path.resolve(strict=False) == (operator / KEPT_FILENAME).resolve(strict=False):
            raise OperatorLogWriteRefusedError(OPERATOR_LOG_MESSAGE)

    def _stamp(self) -> str:
        """When a record reaches the store: the clock's time, or the real one."""
        if self._clock is not None:
            return _format_ts(self._clock())
        return _format_ts(datetime.now(UTC))

    def _write_to_store(self, record: LogRecord) -> LogRecord:
        """Append one record to the store file, numbered as it arrives (LOG-R32).

        The whole line is written in one ``write`` syscall while holding the
        exclusive lock, so a kill either leaves the record whole or leaves at
        most a torn tail — a partial line with no trailing newline. Before
        writing, that torn tail (the fragment a previous kill left) is healed
        off, so the trace always ends with a whole, parseable line: the next
        reader never meets the fragment as a corrupt line in the middle.
        """
        self.place.mkdir(parents=True, exist_ok=True)
        with self.store_path.open("a+b") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            handle.seek(0)
            existing = handle.read()
            # The valid prefix ends at the last complete line. A final fragment
            # with no trailing newline is a torn tail and is dropped before the
            # next write, so it never becomes a corrupt interior line (LOG-R32).
            trimmed = self._torn_tail_prefix(existing)
            if len(trimmed) != len(existing):
                handle.truncate(len(trimmed))
            data, _torn = self._parse_trace(trimmed.decode("utf-8", errors="strict"))
            seq = 1
            for item in data:
                value = item.get("seq")
                if _is_int(value) and value >= 1:
                    seq = max(seq, value + 1)
            stored = dataclasses.replace(record, seq=seq, recorded_at=self._stamp())
            line = f"{stored.to_json_line()}\n".encode()
            # One write syscall: a kill either completes the line or leaves a
            # torn tail that the next writer heals and a reader skips (LOG-R32).
            os.write(handle.fileno(), line)
            handle.flush()
            return stored

    @staticmethod
    def _torn_tail_prefix(data: bytes) -> bytes:
        """The bytes of a trace up to and including its last complete line.

        A file written by appends ends in a newline; a final fragment without
        one is a torn tail a kill left (LOG-R32) and is cut away. The good
        prefix ends in a newline (or is empty), so it holds only whole lines.
        """
        if not data or data.endswith(b"\n"):
            return data
        newline_at = data.rfind(b"\n")
        return data[: newline_at + 1] if newline_at != -1 else b""

    def _append_line(self, path: Path, record: LogRecord) -> None:
        """Append one record to a kept-events file."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            handle.write(f"{record.to_json_line()}\n")

    def _read_records(self, path: Path) -> list[LogRecord]:
        """Every record in one log file; a torn tail is skipped, not a gap (LOG-R32).

        A line in the middle that cannot be read is a corrupt store (LOG-R8)
        and is an error, not a gap. Only a torn tail — a final line with no
        trailing newline that cannot be read — is skipped, and the store fills
        :attr:`torn_tail_dropped` so the reader can warn once and go on.
        """
        if not path.exists():
            return []
        try:
            raw = path.read_bytes()
        except OSError:
            _log_fail("the log store cannot be read")
        try:
            text = _torn_tail_decode(raw)
        except UnicodeDecodeError:
            _log_fail("the log store holds a line that cannot be read")
        data, torn = self._parse_trace(text)
        if torn:
            self.torn_tail_dropped = True
        return [LogRecord.from_dict(item) for item in data]

    def _parse_trace(self, raw: str) -> tuple[list[dict[str, object]], bool]:
        """Split one trace's text into its record data dicts, tolerating a torn tail.

        A torn tail — a final line that cannot be read where the text does not
        end in a newline — is dropped and reported as the second item. Any
        other line that cannot be read is a corrupt store and raises
        :class:`LogError` (LOG-R8). Blank lines are skipped.
        """
        ends_clean = raw.endswith("\n")
        lines = raw.splitlines()
        last_nonblank = next(
            (index for index in range(len(lines) - 1, -1, -1) if lines[index].strip()),
            -1,
        )
        records: list[dict[str, object]] = []
        torn = False
        for index, line in enumerate(lines):
            if not line.strip():
                continue
            try:
                data = json.loads(line)
            except ValueError:
                if index != last_nonblank or ends_clean:
                    _log_fail("the log store holds a line that cannot be read")
                torn = True
                continue
            if not isinstance(data, dict):
                if index != last_nonblank or ends_clean:
                    _log_fail("the log store holds a line that cannot be read")
                torn = True
                continue
            records.append(data)
        return records, torn


class LoopLog:
    """The loop's own writer: every start it opens, it closes (LOG-R5, R6, R7).

    The log is append-only, so "closing" a start means writing its end next
    and never writing anything for it again: an attempt's end closes its
    open ``QUIET`` (no "back" line is written), and ``loop stopped`` closes
    an open ``LOOP PAUSED``. :meth:`recover` writes the ends a dead loop
    left behind, with the cause and the last event time, before a new loop
    starts (DEL-E15).

    Silence is an event (:meth:`idle`): the first look that starts nothing
    writes ``idle`` with the reason, a changed reason rewrites it, and ten
    minutes without any event write it again with ``repeat`` true. A
    running attempt with no sign of life for ten minutes gets one
    ``QUIET`` (:meth:`quiet`), from dev-org's own clock.

    The writer is core policy: it knows the record contract and the loop's
    lifecycle, never an engine or a board adapter. The clock is injectable
    so the 10-minute rules are proven without waiting.
    """

    def __init__(
        self,
        store: FileLogStore,
        project: str,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """Bind the writer to one store, one project and one clock."""
        self.store = store
        self.project = project
        self._clock = clock or (lambda: datetime.now(UTC))
        self._start: LogRecord | None = None
        self._started_at: datetime | None = None
        self._pause: LogRecord | None = None
        self._paused_at: datetime | None = None
        self._last_event_at: datetime | None = None
        self._last_idle_words: str | None = None
        #: Attempt number -> issue number, for every attempt still running.
        self._attempts: dict[int, int] = {}
        #: Attempt number -> the one QUIET written for its current silence.
        self._quiet: dict[int, LogRecord] = {}

    @property
    def open_start(self) -> LogRecord | None:
        """The ``loop started`` record this writer has not ended, if any."""
        return self._start

    @property
    def open_pause(self) -> LogRecord | None:
        """The ``LOOP PAUSED`` record this writer has not ended, if any."""
        return self._pause

    @property
    def open_quiets(self) -> dict[int, LogRecord]:
        """The ``QUIET`` records still open, by attempt number."""
        return dict(self._quiet)

    @property
    def running_issues(self) -> list[int]:
        """The issues of the attempts still running, in attempt order."""
        return sorted(self._attempts.values())

    def _now(self) -> datetime:
        """The writer's one clock."""
        return self._clock()

    @staticmethod
    def _at(record: LogRecord) -> datetime:
        """A record's ``occurred_at`` as a datetime."""
        return datetime.fromisoformat(record.occurred_at)

    def _write(self, record: LogRecord) -> LogRecord:
        """Store one record and remember when the log last heard anything."""
        stored = self.store.append(record)
        self._last_event_at = self._at(stored)
        return stored

    def _newest_event_at(self) -> datetime | None:
        """The newest event in the whole log, whoever wrote it (LOG-R7)."""
        records = self.store.read_all()
        if not records:
            return None
        return max(self._at(record) for record in records)

    def recover(self) -> list[LogRecord]:  # noqa: C901 - one pass over the store's start and end records
        """Write the ends a lost loop never wrote, before this one starts (LOG-R5).

        Reads the store for a start or a pause with no end after it and
        writes one ``loop stopped`` with reason ``lost`` that closes both,
        naming the last event and the attempts that run on. Returns the
        records written; none when every start already has its end.
        """
        records = self.store.read_all()
        if not records:
            return []
        open_start: LogRecord | None = None
        open_pause: LogRecord | None = None
        running: list[int] = []
        for record in records:
            if record.event_type == "loop.started":
                open_start, open_pause, running = record, None, []
            elif record.event_type == "loop.stopped":
                open_start, open_pause, running = None, None, []
            elif record.event_type == "loop.paused":
                open_pause = record
            elif record.event_type == "loop.resumed":
                open_pause = None
            elif record.event_type == "delivery.started" and record.issue is not None:
                if record.issue not in running:
                    running.append(record.issue)
            elif (
                record.event_type in {"delivery.finished", "pr.merged", "issue.closed"}
                and record.issue is not None
            ):
                running = [issue for issue in running if issue != record.issue]
        if open_start is None and open_pause is None:
            return []
        stopped = make_record(
            "loop.stopped",
            self.project,
            {
                "reason": "lost",
                "ran_s": None,
                "last_event_at": records[-1].occurred_at,
                "runs_on": running,
            },
            occurred_at=self._now(),
            causation_id=open_start.event_id if open_start is not None else None,
            text=stop_words("lost"),
        )
        return [self._write(stopped)]

    def started(  # noqa: PLR0913 - one argument per payload field the page requires
        self,
        *,
        version: str | None = None,
        interval_s: int | None = None,
        running_at_once: int | None = None,
        attempt_minutes: int | None = None,
        attempts: int | None = None,
        started_by: str = "dev-org",
        recovered: bool = False,
    ) -> LogRecord:
        """Write ``loop started`` and keep it open until :meth:`stopped` (LOG-R5)."""
        if self._start is not None:
            _log_fail("the loop is already started in this writer")
        text = f"version {version}" if version else ""
        if recovered:
            text = f"{text}; started again by dev-org" if text else "started again by dev-org"
        record = make_record(
            "loop.started",
            self.project,
            {
                "version": version,
                "interval_s": interval_s,
                "running_at_once": running_at_once,
                "attempt_minutes": attempt_minutes,
                "attempts": attempts,
                "started_by": started_by,
            },
            occurred_at=self._now(),
            text=text,
        )
        stored = self._write(record)
        self._start = stored
        self._started_at = self._at(stored)
        return stored

    def idle(
        self,
        *,
        reason: str,
        waiting: Sequence[int] = (),
        held_by: Sequence[int] = (),
        running: Sequence[int] = (),
    ) -> LogRecord | None:
        """Write ``idle`` when the reason is new or the log is silent for 10 minutes.

        The first look that starts nothing writes it; a changed reason
        rewrites it; and when no event has reached the log for ten minutes
        it is written again with ``repeat`` true (LOG-R7). Returns the
        record written, or None when this look changes nothing.
        """
        paused = str(self._pause.payload.get("reason")) if self._pause is not None else None
        words = idle_words(reason, waiting=waiting, held_by=held_by, running=running, paused=paused)
        repeat = False
        if self._last_idle_words is not None and words == self._last_idle_words:
            silent = (
                (self._now() - self._last_event_at).total_seconds() if self._last_event_at is not None else 0
            )
            if silent < IDLE_REPEAT_S:
                return None
            # Another writer may have spoken since this one's last event:
            # the repeat is about the log, not about this writer (LOG-R7).
            newest = self._newest_event_at()
            if newest is not None and (self._last_event_at is None or newest > self._last_event_at):
                self._last_event_at = newest
                return None
            repeat = True
        record = make_record(
            "loop.idle",
            self.project,
            {
                "reason": reason,
                "waiting": list(waiting),
                "held_by": list(held_by),
                "running": list(running),
                "repeat": repeat,
            },
            occurred_at=self._now(),
            text=words,
        )
        stored = self._write(record)
        self._last_idle_words = words
        return stored

    def edited(
        self,
        *,
        issue: int,
        change: Sequence[str],
        by: str,
        next: str,  # noqa: A002 - the log page's field name
    ) -> LogRecord:
        """Write one ``issue.edited`` line: an attempt keeps its text (BOARD-R42).

        The payload carries the three fields the log page requires: what
        changed, who changed it, and what the next attempt does.
        """
        record = make_record(
            "issue.edited",
            self.project,
            {"change": list(change), "by": by, "next": next},
            occurred_at=self._now(),
            issue=issue,
        )
        return self._write(record)

    def paused(self, *, reason: str, resumes: str | None = None) -> LogRecord | None:
        """Write ``LOOP PAUSED`` once; it stays open until resumed or stopped (LOG-R5).

        A pause is one state, not a stream of lines: while one is open no
        second is written, and its reason does not change.
        """
        if self._pause is not None:
            return None
        record = make_record(
            "loop.paused",
            self.project,
            {"reason": reason, "resumes": resumes},
            occurred_at=self._now(),
            text=pause_words(reason),
        )
        stored = self._write(record)
        self._pause = stored
        self._paused_at = self._at(stored)
        return stored

    def resumed(self, *, by: str = "operator") -> LogRecord | None:
        """Write ``loop resumed`` and close the open pause; None when none is open."""
        if self._pause is None:
            return None
        paused_s = (
            int((self._now() - self._paused_at).total_seconds()) if self._paused_at is not None else None
        )
        record = make_record(
            "loop.resumed",
            self.project,
            {"paused_s": paused_s, "by": by},
            occurred_at=self._now(),
            causation_id=self._pause.event_id,
            text=f"after {format_duration(paused_s)}" if paused_s is not None else "",
        )
        stored = self._write(record)
        self._pause = None
        self._paused_at = None
        return stored

    def stopped(self, *, reason: str = "operator", runs_on: Sequence[int] = ()) -> LogRecord:
        """Write ``loop stopped``, closing the open start and any open pause (LOG-R5).

        ``runs_on`` names the attempts that keep running after the stop:
        the loop's end does not cut them, and their lines follow it.
        """
        if self._start is None:
            _log_fail("no loop start is open to end")
        ran_s = (
            int((self._now() - self._started_at).total_seconds()) if self._started_at is not None else None
        )
        last_event_at = self._last_event_at or self._now()
        record = make_record(
            "loop.stopped",
            self.project,
            {
                "reason": reason,
                "ran_s": ran_s,
                "last_event_at": _format_ts(last_event_at),
                "runs_on": list(runs_on),
            },
            occurred_at=self._now(),
            causation_id=self._start.event_id,
            text=stop_words(reason),
            details=[f"ran {format_duration(ran_s)}"] if ran_s is not None else [],
        )
        stored = self._write(record)
        self._start = None
        self._started_at = None
        # loop stopped closes an open LOOP PAUSED: no resumed line follows it.
        self._pause = None
        self._paused_at = None
        return stored

    def attempt_running(self, *, issue: int, attempt: int) -> None:
        """Note an attempt that runs, so idle and stop can name it (LOG-R5)."""
        self._attempts[attempt] = issue

    def attempt_ended(self, *, attempt: int, end_id: str | None = None) -> LogRecord | None:
        """Close an attempt's open QUIET; the end never names QUIET as its cause.

        Returns the ``QUIET`` record it closed, or None. ``end_id`` is the
        event id of the attempt's end, checked against the open ``QUIET``
        so an end can never be written as caused by the quiet it ends
        (LOG-R5 and the field table's ``causation_id``).
        """
        quiet = self._quiet.get(attempt)
        if quiet is not None and end_id == quiet.event_id:
            _invalid("an attempt's end never names QUIET as its cause")
        self._quiet.pop(attempt, None)
        self._attempts.pop(attempt, None)
        return quiet

    def quiet(
        self,
        *,
        attempt: int,
        last_sign_at: datetime,
        engine_alive: bool | None,
        ends_by: datetime | None,
    ) -> LogRecord | None:
        """Write one ``QUIET`` for a silent attempt, and never a second (LOG-R7).

        Only an attempt this writer knows is running can be quiet, only
        after ten minutes without a sign of life, and only once per
        silence: the attempt's next line ends it (LOG-R5).
        """
        issue = self._attempts.get(attempt)
        if issue is None or attempt in self._quiet:
            return None
        silent_s = int((self._now() - last_sign_at).total_seconds())
        if silent_s < QUIET_S:
            return None
        record = make_record(
            "delivery.quiet",
            self.project,
            {
                "silent_s": silent_s,
                "last_sign_at": _format_ts(last_sign_at),
                "engine_alive": engine_alive,
                "ends_by": _format_ts(ends_by) if ends_by is not None else None,
            },
            issue=issue,
            attempt=attempt,
            occurred_at=self._now(),
            text=f"no sign of life for {format_duration(silent_s)}",
        )
        stored = self._write(record)
        self._quiet[attempt] = stored
        return stored


__all__ = [
    "CLAIMED_FIELDS",
    "ENGINE_SOURCED",
    "EVENT_TYPES",
    "IDLE_REPEAT_S",
    "KEPT_FILENAME",
    "LOG_DIR_ENV",
    "OPERATOR_LOG_MESSAGE",
    "PAUSE_WORDS",
    "QUIET_S",
    "SCHEMA",
    "SOURCE_VALUES",
    "STORE_FILENAME",
    "DeliveryDiff",
    "DeliveryWork",
    "FileLogStore",
    "InvalidRecordError",
    "LogError",
    "LogRecord",
    "LoopLog",
    "OperatorLogWriteRefusedError",
    "UnknownEventError",
    "delivery_work_line",
    "format_duration",
    "format_money",
    "format_tokens",
    "idle_words",
    "journal_session_usage",
    "make_record",
    "measure_delivery_work",
    "operator_place",
    "pause_words",
    "stop_words",
    "usage_line",
    "used_line",
    "validate_record",
    "word_for",
]
