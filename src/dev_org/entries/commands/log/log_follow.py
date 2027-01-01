"""``dev-org log --follow``: keep reading the log and print each new event.

The ``log`` command prints one page and stops; with ``--follow`` it keeps
polling the store and adds each new event as it arrives (LOG-R19). This
module is that loop, split into its steps: read the store, pick what is
new, place each new event (a line of its own, or a fold that grows), and
draw the live line. The settings of one follow travel as one object.
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log_door import (
    FileLogStore,
    LogError,
    LogRecord,
    LogTail,
    log_reading,
    log_view,
)
from dev_org.entries.cli import cli_shell

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

#: How often ``--follow`` re-reads the store, so a new event's line
#: reaches the screen within 2 seconds of reaching the store (LOG-R19).
POLL_S = 1.0


@dataclass(frozen=True)
class Window:
    """Which events the question asks for: one issue, and a time window."""

    issue: int | None
    since: datetime | None
    until: datetime | None = None


@dataclass(frozen=True)
class FollowSettings:
    """Everything one ``--follow`` on the page needs besides the store.

    ``clock``, ``sleep`` and ``terminal`` default to the real clock, the
    real wait and whether stdout is a terminal; a test passes its own.
    """

    issue: int | None
    since: datetime | None
    project: str
    read_at: datetime
    narrow: bool
    color: bool
    utf8: bool
    clock: Callable[[], datetime] | None = None
    sleep: Callable[[float], None] | None = None
    terminal: bool | None = None


def is_terminal() -> bool:
    """Whether stdout is a terminal: the live line and the colour need one."""
    try:
        return bool(sys.stdout.isatty())
    except AttributeError, OSError, ValueError:
        return False


def kept_pending(store: FileLogStore) -> int:
    """How many events are kept on the hub and not in the log yet (LOG-R8)."""
    try:
        return len(store.kept_records())
    except LogError:
        return 0


def last_seq(records: Sequence[LogRecord]) -> int:
    """The highest store number seen, so a follow knows what is new."""
    if not records:
        return 0
    return max((record.seq or 0) for record in records)


def _now() -> datetime:
    """The moment now, in the local zone."""
    return datetime.now(UTC).astimezone()


def _end_on_ctrl_c(*, down: bool) -> int:
    """Ctrl-C ends the follow: with 3 while the log is down, else as an interrupt (LOG-R19).

    An interrupt is raised again, so the command's one boundary ends it
    quietly with the shell's code 130 (CLI-R42), as every long-running command.
    """
    if down:
        return int(cli_shell.Exit.UNREACHABLE)
    raise KeyboardInterrupt


def follow_json(
    store: FileLogStore,
    records: Sequence[LogRecord],
    window: Window,
    sleep: Callable[[float], None] | None = None,
    *,
    tail: LogTail | None = None,
) -> int:
    """The JSON stream: one object per line until Ctrl-C (LOG-R19, LOG-R21).

    ``tail`` is the reader that read ``records``, so a poll reads only what
    the store gained since; without one, the first poll reads the whole store.
    """
    wait = sleep or time.sleep
    rows, _hidden = log_view.selection(records, issue=window.issue, since=window.since, until=window.until)
    for record in rows:
        cli_shell.result(record.to_json_line())
    stream = _JsonStream(last_seq(records), tail or LogTail(store.store_path))
    try:
        while True:
            wait(POLL_S)
            stream.poll()
    except KeyboardInterrupt:
        return _end_on_ctrl_c(down=stream.down)


class _JsonStream:
    """One JSON follow: the last store number printed and whether the log is down."""

    def __init__(self, seen: int, tail: LogTail) -> None:
        self.seen = seen
        self.tail = tail
        self.down = False

    def poll(self) -> None:
        """Read what the store gained since the last look and print every event not printed yet."""
        try:
            fresh = self.tail.read()
        except LogError:
            self.down = True
            return
        self.down = False
        for record in fresh:
            self._print_if_new(record)

    def _print_if_new(self, record: LogRecord) -> None:
        """Print one record when its store number is past the last printed."""
        if record.seq is None or record.seq <= self.seen:
            return
        cli_shell.result(record.to_json_line())
        self.seen = record.seq


def print_page(
    store: FileLogStore,
    records: Sequence[LogRecord],
    settings: FollowSettings,
    *,
    until: datetime | None = None,
) -> None:
    """Print the log page: all of ``dev-org log``, and the first part of ``--follow``.

    Both print through this one function, so the history a follow opens
    with is the page the operator just read (LOG-R19).
    """
    print_records(records, settings, until=until, kept=kept_pending(store))


def print_records(
    records: Sequence[LogRecord],
    settings: FollowSettings,
    *,
    until: datetime | None,
    kept: int,
) -> None:
    """Print the log page of ``records``, with ``kept`` events not in the log yet.

    A client that reads through the hub has no store of its own, so it
    prints here with none kept (CLI-R40).
    """
    for line in log_view.render(
        records,
        log_view.LogView(
            project=settings.project,
            read_at=settings.read_at,
            issue=settings.issue,
            since=settings.since,
            until=until,
            narrow=settings.narrow,
            color=settings.color,
            utf8=settings.utf8,
            kept_pending=kept,
        ),
    ):
        cli_shell.result(line)


def follow_view(
    store: FileLogStore,
    records: Sequence[LogRecord],
    settings: FollowSettings,
    *,
    tail: LogTail | None = None,
) -> int:
    """``--follow`` on the page: the view, then every new event (LOG-R19).

    Line 1 is printed once. A new event adds its line within 2 seconds of
    reaching the store, and a fold that grows rewrites its own lines. The
    last line is the live line, rewritten in place at least every 5
    seconds. Output that is not a terminal gets no live line and no
    colour; there a fold is printed once it has ended, so a pipe gets the
    same lines as a look back. Ctrl-C ends the view, never the work.
    ``tail`` is the reader that read ``records``, as for :func:`follow_json`.
    """
    terminal = is_terminal() if settings.terminal is None else settings.terminal
    rows, _hidden = log_view.selection(records, issue=settings.issue, since=settings.since)
    print_page(store, records, settings)
    view = _FollowView(settings, rows, terminal=terminal)
    view.start(records)
    return view.run(tail or LogTail(store.store_path), settings.sleep or time.sleep)


class _FollowView:
    """The state of one follow on the page, and one method per step of a poll."""

    def __init__(self, settings: FollowSettings, rows: Sequence[LogRecord], *, terminal: bool) -> None:
        self.settings = settings
        self.clock = settings.clock or _now
        self.terminal = terminal
        form_width = log_view.NARROW_WIDTH if settings.narrow else log_view.STANDARD_WIDTH
        columns = log_view.issue_width(rows)
        gap = len(log_view.GAP)
        text_column = log_view.TIME_WIDTH + gap + columns + gap + log_view.WORD_WIDTH + gap
        room = max(form_width - text_column, 1)
        self.form = log_view.EventForm(
            read_at=settings.read_at,
            issue_width=columns,
            room=room,
            indent=" " * text_column,
            narrow=settings.narrow,
            color=settings.color,
            utf8=settings.utf8,
        )
        self.day = self._last_day(rows)
        self.seen = 0
        self.group: list[LogRecord] = []
        self.held_day: list[str] = []
        self.group_lines = 0
        self.down = False
        #: The last good read of the store, so the live line can say ``stale`` (TMUX-R12).
        self.last_good: datetime | None = None
        #: The reader of what the store gains, set when the polls start.
        self.tail: LogTail | None = None
        #: The live line's words and the tail version they were worked out for.
        self.words: tuple[int, str] | None = None

    def _last_day(self, rows: Sequence[LogRecord]) -> date | None:
        """The day of the last event shown, so the next day line is known."""
        if not rows:
            return None
        last = log_view.local_time(rows[-1].occurred_at, self.settings.read_at.tzinfo)
        return last.date() if last is not None else None

    def start(self, records: Sequence[LogRecord]) -> None:
        """Remember what was shown, and draw the first live line."""
        self.seen = last_seq(records)
        self.last_good = self.clock()
        self._show_live(records)

    def run(self, tail: LogTail, sleep: Callable[[float], None]) -> int:
        """Poll until Ctrl-C, which ends the view, never the work (LOG-R19).

        Each poll reads only what the store gained since the last one (issue #6400).
        """
        self.tail = tail
        try:
            while True:
                sleep(POLL_S)
                self._poll(tail)
        except KeyboardInterrupt:
            if not self.terminal:
                self._flush_group()
            return _end_on_ctrl_c(down=self.down)

    def _poll(self, tail: LogTail) -> None:
        """One poll: read the store, place what is new, redraw the live line."""
        fresh = self._read(tail)
        if fresh is None:
            return
        self._take(fresh)
        if self.terminal:
            self._live(self._live_text())

    def _read(self, tail: LogTail) -> list[LogRecord] | None:
        """The records the store gained since the last poll, or None while the log cannot be read."""
        try:
            fresh = tail.read()
        except LogError:
            # A follow that loses the log keeps its lines, and its live
            # line says so and retries (LOG-E15).
            self.down = True
            self._live(self._with_state(f"now {self.clock():%H:%M:%S}, LOG DOWN, retrying"))
            return None
        self.down = False
        self.last_good = self.clock()
        return list(fresh)

    def _take(self, fresh: Sequence[LogRecord]) -> None:
        """Place every record past the last store number seen."""
        new = [record for record in fresh if record.seq is not None and record.seq > self.seen]
        if not new:
            return
        self.seen = last_seq(fresh)
        for record in new:
            self._place(record)

    def _place(self, record: LogRecord) -> None:
        """One new event: a fold that grows, a fold that opens, or a line alone."""
        key = log_view.fold_key(record)
        if key is None:
            self._place_alone(record)
        elif self.group and log_view.fold_key(self.group[-1]) == key:
            self._grow(record)
        else:
            self._open(record)

    def _grow(self, record: LogRecord) -> None:
        """The fold grows: on a terminal it rewrites its own lines."""
        self.group.append(record)
        if not self.terminal:
            return
        block = self._fold_lines(self.group)
        self._rewrite_fold(block, self._live_text())
        self.group_lines = len(block)

    def _open(self, record: LogRecord) -> None:
        """A new fold opens; a pipe holds it until the run has ended."""
        day_out, block = self._parts(record)
        if self.terminal:
            self._write([*day_out, *block])
            self.group, self.group_lines = [record], len(block)
            return
        # A pipe holds the run until it has ended, so it gets the same
        # lines as a look back.
        self.group, self.held_day = [record], day_out

    def _place_alone(self, record: LogRecord) -> None:
        """An event that never folds ends the open fold and prints its lines."""
        if self.terminal:
            self.group, self.group_lines = [], 0
        else:
            self._flush_group()
        day_out, block = self._parts(record)
        self._write([*day_out, *block])

    def _parts(self, record: LogRecord) -> tuple[list[str], list[str]]:
        """The day line a record needs (maybe none) and its own event lines."""
        day_out: list[str] = []
        local = log_view.local_time(record.occurred_at, self.settings.read_at.tzinfo)
        if local is not None and local.date() != self.day:
            day_out.append(log_view.day_line(local))
            self.day = local.date()
        return day_out, self._event_lines(record)

    def _fold_lines(self, group: list[LogRecord]) -> list[str]:
        """The lines the open fold shows now: the fold as one event's lines."""
        return self._event_lines(log_view.fold(group, self.settings.read_at)[0])

    def _event_lines(self, record: LogRecord) -> list[str]:
        """One event's lines in this view's form."""
        return log_view.event_lines(record, self.form)

    def _write(self, lines: Sequence[str]) -> None:
        """Print finished lines, clearing the live line first on a terminal."""
        if self.terminal and lines:
            # The live line has no line break after it; clear it first, or
            # the first new line would be glued onto its end (14.12).
            sys.stdout.write("\r\033[K")
            sys.stdout.flush()
        for line in lines:
            cli_shell.result(line.rstrip())

    def _flush_group(self) -> None:
        """Print the open fold where a pipe holds it: once the run has ended."""
        if self.group:
            self._write([*self.held_day, *self._fold_lines(self.group)])
        self.group, self.held_day = [], []

    def _rewrite_fold(self, block: list[str], live: str) -> None:
        """Rewrite the open fold block and the live line below it, in place."""
        sys.stdout.write(f"\r\033[{self.group_lines}A\033[J")
        for line in block:
            sys.stdout.write(f"{line.rstrip()}\n")
        sys.stdout.write(live)
        sys.stdout.flush()

    def _live_text(self) -> str:
        """The live line for every record read so far, worked out again only when they changed."""
        tail = self.tail
        version = tail.version if tail is not None else -1
        if self.words is None or self.words[0] != version:
            records = tail.records if tail is not None else []
            self.words = (version, log_view.live_words(records))
        return self._with_state(f"now {self.clock():%H:%M:%S}, {self.words[1]}")

    def _show_live(self, records: Sequence[LogRecord]) -> None:
        """Redraw the live line from the records just read."""
        if self.terminal:
            self._live(self._with_state(log_view.live_line(records, now=self.clock())))

    def _with_state(self, text: str) -> str:
        """The live line ending in the log's state, the word the truth bar says (TMUX-R12)."""
        reading = log_reading(self.clock(), self.last_good, read_failed=self.down)
        return f"{text}, log {reading.state}"

    def _live(self, text: str) -> None:
        """Rewrite the live line in place, on a terminal only."""
        if not self.terminal:
            return
        sys.stdout.write(f"\r\033[K{text}")
        sys.stdout.flush()
