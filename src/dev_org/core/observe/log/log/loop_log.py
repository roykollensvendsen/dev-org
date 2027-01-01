"""The loop's own journal writer: every start it opens, it closes (LOG-R5).

:class:`LoopLog` writes ``idle`` when a look starts nothing, one ``QUIET``
per silent attempt, and the ends a lost loop never wrote (LOG-R5, LOG-R6,
LOG-R7). It knows the record contract and the loop's lifecycle, never an
engine or a board adapter.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log.schema import (
    IDLE_REPEAT_S,
    QUIET_S,
    LogRecord,
    _format_ts,
    _invalid,
    _log_fail,
    idle_words,
    make_record,
    pause_words,
    stop_words,
)
from dev_org.core.observe.log.log.usage import format_duration

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.core.observe.log.log.store import FileLogStore


#: The events that end a running delivery.
_DELIVERY_ENDS = frozenset({"delivery.finished", "pr.merged", "issue.closed"})


@dataclass
class _LeftOpen:
    """What the log leaves open after the records noted so far, oldest first (LOG-R5)."""

    start: LogRecord | None = None
    pause: LogRecord | None = None
    #: The issues of the deliveries still running, in the order they started.
    running: list[int] = field(default_factory=list)

    def note(self, record: LogRecord) -> None:
        """Take in the next record: it opens something, ends something, or changes nothing."""
        if record.event_type in {"loop.started", "loop.stopped"}:
            self.start = record if record.event_type == "loop.started" else None
            self.pause = None
            self.running = []
        elif record.event_type == "loop.paused":
            self.pause = record
        elif record.event_type == "loop.resumed":
            self.pause = None
        elif record.issue is not None:
            self._note_delivery(record.event_type, record.issue)

    def _note_delivery(self, event_type: str, issue: int) -> None:
        """Add the issue when its delivery starts, and drop it when the delivery ends."""
        if event_type == "delivery.started" and issue not in self.running:
            self.running.append(issue)
        elif event_type in _DELIVERY_ENDS and issue in self.running:
            self.running.remove(issue)


def _left_open(records: Sequence[LogRecord]) -> _LeftOpen:
    """Read the log from its oldest record and answer what it leaves open; writes nothing."""
    left = _LeftOpen()
    for record in records:
        left.note(record)
    return left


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

    def recover(self) -> list[LogRecord]:
        """Write the ends a lost loop never wrote, before this one starts (LOG-R5).

        Reads the store for a start or a pause with no end after it and
        writes one ``loop stopped`` with reason ``lost`` that closes both,
        naming the last event and the attempts that run on. Returns the
        records written; none when every start already has its end.
        """
        records = self.store.read_all()
        left = _left_open(records)
        if left.start is None and left.pause is None:
            return []
        stopped = make_record(
            "loop.stopped",
            self.project,
            {
                "reason": "lost",
                "ran_s": None,
                "last_event_at": records[-1].occurred_at,
                "runs_on": left.running,
            },
            occurred_at=self._now(),
            causation_id=left.start.event_id if left.start is not None else None,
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

    def stopped(
        self, *, reason: str = "operator", runs_on: Sequence[int] = (), requested_by: str | None = None
    ) -> LogRecord:
        """Write ``loop stopped``, closing the open start and any open pause (LOG-R5).

        ``runs_on`` names the attempts that keep running after the stop:
        the loop's end does not cut them, and their lines follow it.
        ``requested_by`` is who wrote the stop request, and the line names
        them (LOG-R26); None when the loop ended with no request. The record
        keeps it only in its words until the log page's catalogue names a
        ``requested_by`` field.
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
            text=stop_words(reason, requested_by),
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
