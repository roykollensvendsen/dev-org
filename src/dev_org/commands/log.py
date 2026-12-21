"""The ``log`` command: the log page, its filters, its follow and its JSON.

The page itself is built by :mod:`dev_org.core.views.log_view` from the records
of the one store (LOG-R10 to LOG-R23). This module is the command's own
argument handling and the few facts the page needs from the world: where
the store is, the terminal's width, the moment of reading, and whether
colour and the UTF-8 marks are allowed (CLI-R14, CLI-R15).

The question is typed here and answered by the page: an issue number, a
``--since``/``--until`` window in the forms of LOG-R20, and ``--follow``
to keep reading. Without ``--since`` the page shows the newest 200 events
that match the question (LOG-R18). ``--json`` prints the same events as
``dev-org.event.v1`` records, one per line, and an error as one
``dev-org.error.v1`` object on stderr (LOG-R21, CLI-R35). When the store
cannot be read, only the error of CLI-R18 is printed and the exit code
is 3 (LOG-R8).
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import UTC, date, datetime, timedelta, timezone
from typing import TYPE_CHECKING

from dev_org import cli_shell
from dev_org.core.log import FileLogStore, LogError, LogRecord
from dev_org.core.views import log_view
from dev_org.sinks.records import log_store

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Sequence

#: The project a view of an empty log names: the repository this program
#: delivers on, as every command that takes one defaults to it.
_PROJECT_DEFAULT = "roykollensvendsen/dev-org"

#: How often ``--follow`` re-reads the store, so a new event's line
#: reaches the screen within 2 seconds of reaching the store (LOG-R19).
POLL_S = 1.0

#: The why: of a time that cannot be read (LOG-E8).
_TIME_HELP = "a time reads like 09:15, 2026-12-01, 2026-12-01T09:15, 2h or today"

#: The forms a --since/--until time reads in (LOG-R20).
_CLOCK = re.compile(r"^(\d{2}):(\d{2})(?::(\d{2}))?$")
_DAY = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_DAY_TIME = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?(Z|[+-]\d{2}:\d{2})?$")
_RELATIVE = re.compile(r"^(\d+)([smhd])$")
_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}

#: The bounds of a clock time (LOG-R20): 24 hours, 60 minutes, 60 seconds.
_MAX_HOUR = 23
_MAX_MINUTE = 59
_MAX_SECOND = 59


def log(args: argparse.Namespace) -> int:
    """Show the log: the events of the whole log or of one issue, oldest first.

    The page opens with the two lines every view opens with: the count of
    what needs the operator, with the first alarm that holds in front, and
    the project, the time of reading and the zone. Then come the day lines
    and one event per line; neighbouring repeats fold into one line that
    shows time. Without --since the newest 200 events are shown; --since
    and --until look back over the page's time forms; --follow keeps
    reading until Ctrl-C; --json prints the events as records, one object
    per line. The narrow form (40 columns) is chosen when the terminal is
    narrower than 80 columns, or with --narrow.
    """
    try:
        return _log(args)
    except cli_shell.CliError as error:
        # With --json an error is one dev-org.error.v1 object on stderr
        # (LOG-R21, CLI-R35); without it, the shell renders the three
        # lines of CLI-R7.
        if getattr(args, "json", False):
            _error_object(error)
            return int(error.exit)
        raise


def _log(args: argparse.Namespace) -> int:
    """One reading of the log: the question, the store, and the answer."""
    typed_issue = getattr(args, "issue", None)
    issue = cli_shell.issue_arg(typed_issue, command="log") if typed_issue is not None else None
    now = datetime.now().astimezone()
    since_text = getattr(args, "since", None)
    until_text = getattr(args, "until", None)
    since = _parse_time(since_text, "--since", now=now)
    until = _parse_time(until_text, "--until", now=now)
    follow = bool(getattr(args, "follow", False))
    # The line is checked before the store is reached (the exit-code table):
    # a typed-wrong window never costs a read.
    if until is not None and follow:
        raise cli_shell.usage(
            "--follow cannot take --until",
            why="following keeps reading after --until ends, so the two cannot stand together",
            next_step="dev-org log --help",
        )
    if since is not None and until is not None and until < since:
        raise cli_shell.usage(
            f"--until {until_text} is before --since {since_text}",
            why="the window would be empty: --until ends before --since begins",
            next_step="dev-org log --help",
        )
    store = log_store()
    try:
        records = store.read_all()
    except LogError as error:
        # The page of an unreadable log is the error itself (LOG-R8): only
        # the error of CLI-R18, and the exit code 3.
        raise _unreadable(store, error) from None
    # A torn tail — a final line a kill left with no trailing newline — is
    # skipped by the reader, which warns once and reads the rest (LOG-R32).
    if store.torn_tail_dropped:
        cli_shell.warning("the log ends with a line that cannot be read; the events before it are shown")
    read_at = datetime.now(UTC).astimezone()
    narrow = bool(getattr(args, "narrow", False)) or _width() < log_view.STANDARD_WIDTH
    color = _terminal() and "NO_COLOR" not in os.environ
    if getattr(args, "json", False):
        return _json(store, records, issue=issue, since=since, until=until, follow=follow)
    if follow:
        return _follow_view(
            store,
            records,
            issue=issue,
            since=since,
            project=_project(records),
            read_at=read_at,
            narrow=narrow,
            color=color,
            utf8=_names_utf8(),
        )
    for line in log_view.render(
        records,
        project=_project(records),
        read_at=read_at,
        issue=issue,
        since=since,
        until=until,
        narrow=narrow,
        color=color,
        utf8=_names_utf8(),
        kept_pending=_kept_pending(store),
    ):
        cli_shell.result(line)
    return int(cli_shell.Exit.OK)


def parse_time(text: str | None, *, now: datetime) -> datetime | None:
    """One ``--since``/``--until`` value as a moment, or None when it does not read.

    The forms are the page's (LOG-R20): ``HH:MM`` or ``HH:MM:SS`` today (or
    yesterday when that is later than now), ``YYYY-MM-DD`` the start of that
    day, ``YYYY-MM-DDTHH:MM`` local (or exact with a zone), a number with
    ``s``/``m``/``h``/``d`` that long before now, and ``today``/``yesterday``
    the start of those days. ``flow --since`` shares this so the two commands
    read a time in the same forms.
    """
    if text is None:
        return None
    return _parse_form(str(text).strip(), now=now)


def _parse_time(text: str | None, flag: str, *, now: datetime) -> datetime | None:
    """One --since/--until value as a moment (LOG-R20).

    A time that cannot be read is a usage error with exit code 2 and
    nothing on stdout (LOG-E8).
    """
    if text is None:
        return None
    typed = str(text).strip()
    parsed = _parse_form(typed, now=now)
    if parsed is None:
        raise cli_shell.usage(
            f'cannot read "{typed}" as a time for {flag}',
            why=_TIME_HELP,
            next_step="dev-org log --help",
        )
    return parsed


def _parse_form(typed: str, *, now: datetime) -> datetime | None:
    """One time in the page's forms, or None when the form does not read.

    The forms (LOG-R20): ``HH:MM`` or ``HH:MM:SS`` is that time today,
    local, and the same time yesterday when that is later than now;
    ``YYYY-MM-DD`` is the start of that day; ``YYYY-MM-DDTHH:MM`` with
    seconds optional is local, and with ``Z`` or an offset that exact
    moment; a number with ``s``, ``m``, ``h`` or ``d`` is that long before
    now; ``today`` and ``yesterday`` are the start of those days.
    """
    if typed in ("today", "yesterday"):
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return start if typed == "today" else start - timedelta(days=1)
    for parse in (_clock_time, _day_start, _day_time, _relative):
        parsed = parse(typed, now=now)
        if parsed is not None:
            return parsed
    return None


def _clock_time(typed: str, *, now: datetime) -> datetime | None:
    """``HH:MM`` or ``HH:MM:SS``: that time today, or yesterday when later than now."""
    match = _CLOCK.match(typed)
    if match is None:
        return None
    hour, minute = int(match[1]), int(match[2])
    second = int(match[3]) if match[3] else 0
    if hour > _MAX_HOUR or minute > _MAX_MINUTE or second > _MAX_SECOND:
        return None
    candidate = now.replace(hour=hour, minute=minute, second=second, microsecond=0)
    if candidate > now:
        candidate -= timedelta(days=1)
    return candidate


def _day_start(typed: str, *, now: datetime) -> datetime | None:
    """``YYYY-MM-DD``: the start of that day, local."""
    match = _DAY.match(typed)
    if match is None:
        return None
    try:
        return datetime(int(match[1]), int(match[2]), int(match[3]), tzinfo=now.tzinfo)
    except ValueError:
        return None


def _day_time(typed: str, *, now: datetime) -> datetime | None:
    """``YYYY-MM-DDTHH:MM``: local, or the exact moment when a zone is named."""
    match = _DAY_TIME.match(typed)
    if match is None:
        return None
    try:
        moment = datetime(
            int(match[1]),
            int(match[2]),
            int(match[3]),
            int(match[4]),
            int(match[5]),
            int(match[6]) if match[6] else 0,
            tzinfo=now.tzinfo,
        )
    except ValueError:
        return None
    zone = match[7]
    if zone == "Z":
        return moment.replace(tzinfo=UTC)
    if zone:
        sign = -1 if zone[0] == "-" else 1
        offset = timedelta(hours=int(zone[1:3]), minutes=int(zone[4:6])) * sign
        return moment.replace(tzinfo=timezone(offset))
    return moment


def _relative(typed: str, *, now: datetime) -> datetime | None:
    """A number with ``s``, ``m``, ``h`` or ``d``: that long before now."""
    match = _RELATIVE.match(typed)
    if match is None:
        return None
    return now - timedelta(**{_UNITS[match[2]]: int(match[1])})


def _unreadable(store: FileLogStore, error: LogError) -> cli_shell.CliError:
    """The one answer when the log cannot be read (LOG-R8, CLI-R18, exit 3).

    The ``why:`` names the cause and since when: the time of the ``LOG
    DOWN`` event kept on the hub. Without one, the time is left out. An
    unreadable log never looks empty, so nothing else is printed.
    """
    why = str(error)
    down_at = _down_since(store)
    if down_at is not None:
        why = f"{why} since {down_at:%H:%M}"
    return cli_shell.unreachable("the log cannot be read", why=why, next_step="dev-org doctor")


def _down_since(store: FileLogStore) -> datetime | None:
    """The time of the newest LOG DOWN event kept on the hub, or None."""
    try:
        kept = store.kept_records()
    except LogError:
        return None
    downs = [record for record in kept if record.event_type == "source.lost"]
    if not downs:
        return None
    newest = max(downs, key=lambda record: record.occurred_at)
    try:
        return datetime.fromisoformat(newest.occurred_at).astimezone()
    except ValueError:
        return None


def _kept_pending(store: FileLogStore) -> int:
    """How many events are kept on the hub and not in the log yet (LOG-R8)."""
    try:
        return len(store.kept_records())
    except LogError:
        return 0


def _json(  # noqa: PLR0913 - one argument per input the reading owns
    store: FileLogStore,
    records: Sequence[LogRecord],
    *,
    issue: int | None,
    since: datetime | None,
    until: datetime | None,
    follow: bool,
    sleep: Callable[[float], None] | None = None,
) -> int:
    """``--json``: the same events in the same order, one object per line (LOG-R21).

    Nothing else goes to stdout: no header, no day line, no fold, no live
    line. With ``--follow`` it is a stream: new events are appended as
    objects as they reach the store.
    """
    if follow:
        return _follow_json(store, records, issue=issue, since=since, until=until, sleep=sleep)
    rows, _hidden = log_view.selection(records, issue=issue, since=since, until=until)
    for record in rows:
        cli_shell.result(record.to_json_line())
    return int(cli_shell.Exit.OK)


def _follow_json(  # noqa: PLR0913 - one argument per input the stream owns
    store: FileLogStore,
    records: Sequence[LogRecord],
    *,
    issue: int | None,
    since: datetime | None,
    until: datetime | None,
    sleep: Callable[[float], None] | None = None,
) -> int:
    """The JSON stream: one object per line until Ctrl-C (LOG-R19, LOG-R21)."""
    sleep = sleep or time.sleep
    rows, _hidden = log_view.selection(records, issue=issue, since=since, until=until)
    for record in rows:
        cli_shell.result(record.to_json_line())
    last_seq = _last_seq(records)
    down = False
    try:
        while True:
            sleep(POLL_S)
            try:
                fresh = store.read_all()
            except LogError:
                down = True
                continue
            down = False
            for record in fresh:
                if record.seq is not None and record.seq > last_seq:
                    cli_shell.result(record.to_json_line())
                    last_seq = record.seq
    except KeyboardInterrupt:
        # Ctrl-C ends the follow; the code says whether the log was down (LOG-R19).
        return int(cli_shell.Exit.UNREACHABLE if down else cli_shell.Exit.OK)


def _follow_view(  # noqa: C901, PLR0912, PLR0913, PLR0915 - one follow loop over one poll at a time
    store: FileLogStore,
    records: Sequence[LogRecord],
    *,
    issue: int | None,
    since: datetime | None,
    project: str,
    read_at: datetime,
    narrow: bool,
    color: bool,
    utf8: bool,
    clock: Callable[[], datetime] | None = None,
    sleep: Callable[[float], None] | None = None,
    terminal: bool | None = None,
) -> int:
    """``--follow`` on the page: the view, then every new event (LOG-R19).

    Line 1 is printed once. A new event adds its line within 2 seconds of
    reaching the store, and a fold that grows rewrites its own lines. The
    last line is the live line, rewritten in place at least every 5
    seconds. Output that is not a terminal gets no live line and no
    colour; there a fold is printed once it has ended, so a pipe gets the
    same lines as a look back. Ctrl-C ends the view, never the work.
    """
    clock = clock or (lambda: datetime.now(UTC).astimezone())
    sleep = sleep or time.sleep
    terminal = _terminal() if terminal is None else terminal

    rows, _hidden = log_view.selection(records, issue=issue, since=since)
    form_width = log_view.NARROW_WIDTH if narrow else log_view.STANDARD_WIDTH
    columns = log_view.issue_width(rows)
    gap = len(log_view.GAP)
    text_column = log_view.TIME_WIDTH + gap + columns + gap + log_view.WORD_WIDTH + gap
    room = max(form_width - text_column, 1)
    indent = " " * text_column

    for line in log_view.render(
        records,
        project=project,
        read_at=read_at,
        issue=issue,
        since=since,
        narrow=narrow,
        color=color,
        utf8=utf8,
        kept_pending=_kept_pending(store),
    ):
        cli_shell.result(line)

    day: date | None = None
    if rows:
        last = log_view.local_time(rows[-1].occurred_at, read_at.tzinfo)
        day = last.date() if last is not None else None
    last_seq = _last_seq(records)
    group: list[LogRecord] = []
    held_day: list[str] = []
    group_lines = 0
    down = False

    def parts_of(record: LogRecord) -> tuple[list[str], list[str]]:
        """The day line a record needs (maybe none) and its own event lines."""
        nonlocal day
        day_out: list[str] = []
        local = log_view.local_time(record.occurred_at, read_at.tzinfo)
        if local is not None and (day is None or local.date() != day):
            day_out.append(log_view.day_line(local))
            day = local.date()
        block = log_view.event_lines(
            record,
            read_at=read_at,
            issue_width=columns,
            room=room,
            indent=indent,
            narrow=narrow,
            color=color,
            utf8=utf8,
        )
        return day_out, block

    def block_of(open_group: list[LogRecord]) -> list[str]:
        """The lines the open fold shows now: the fold as one event's lines."""
        folded = log_view.fold(open_group, read_at)[0]
        return log_view.event_lines(
            folded,
            read_at=read_at,
            issue_width=columns,
            room=room,
            indent=indent,
            narrow=narrow,
            color=color,
            utf8=utf8,
        )

    def write(lines: Sequence[str]) -> None:
        if terminal and lines:
            # The live line has no line break after it; clear it first, or
            # the first new line would be glued onto its end (14.12).
            sys.stdout.write("\r\033[K")
            sys.stdout.flush()
        for line in lines:
            cli_shell.result(line.rstrip())

    def flush_group() -> None:
        """Print the open fold where a pipe holds it: once the run has ended."""
        nonlocal group, held_day
        if group:
            write([*held_day, *block_of(group)])
        group, held_day = [], []

    def rewrite_fold(block: list[str], live: str) -> None:
        """Rewrite the open fold block and the live line below it, in place."""
        sys.stdout.write(f"\r\033[{group_lines}A\033[J")
        for line in block:
            sys.stdout.write(f"{line.rstrip()}\n")
        sys.stdout.write(live)
        sys.stdout.flush()

    if terminal:
        sys.stdout.write(f"\r\033[K{log_view.live_line(records, now=clock())}")
        sys.stdout.flush()

    try:
        while True:
            sleep(POLL_S)
            try:
                fresh = store.read_all()
            except LogError:
                # A follow that loses the log keeps its lines, and its live
                # line says so and retries (LOG-E15).
                down = True
                if terminal:
                    sys.stdout.write(f"\r\033[Know {clock():%H:%M:%S}, LOG DOWN, retrying")
                    sys.stdout.flush()
                continue
            down = False
            new = [record for record in fresh if record.seq is not None and record.seq > last_seq]
            if new:
                last_seq = max(record.seq or 0 for record in fresh)
                for record in new:
                    key = log_view.fold_key(record)
                    if key is not None and group and log_view.fold_key(group[-1]) == key:
                        # The fold grows: it rewrites its own lines.
                        group.append(record)
                        if terminal:
                            block = block_of(group)
                            rewrite_fold(block, log_view.live_line(fresh, now=clock()))
                            group_lines = len(block)
                    elif key is not None:
                        day_out, block = parts_of(record)
                        if terminal:
                            write([*day_out, *block])
                            group, group_lines = [record], len(block)
                        else:
                            # A pipe holds the run until it has ended, so it
                            # gets the same lines as a look back.
                            group, held_day = [record], day_out
                    else:
                        if terminal:
                            group, group_lines = [], 0
                        else:
                            flush_group()
                        day_out, block = parts_of(record)
                        write([*day_out, *block])
            if terminal:
                sys.stdout.write(f"\r\033[K{log_view.live_line(fresh, now=clock())}")
                sys.stdout.flush()
    except KeyboardInterrupt:
        # Ctrl-C ends the view, never the work (LOG-R19).
        if not terminal:
            flush_group()
        return int(cli_shell.Exit.UNREACHABLE if down else cli_shell.Exit.OK)
    return int(cli_shell.Exit.OK)


def _last_seq(records: Sequence[LogRecord]) -> int:
    """The highest store number seen, so a follow knows what is new."""
    return max((record.seq or 0) for record in records) if records else 0


def _error_object(error: cli_shell.CliError) -> None:
    """One ``dev-org.error.v1`` object on stderr (LOG-R21, CLI-R35)."""
    cli_shell.progress(json.dumps(cli_shell.error_object(error), ensure_ascii=False))


def _terminal() -> bool:
    """Whether stdout is a terminal: the live line and the colour need one."""
    try:
        return bool(sys.stdout.isatty())
    except AttributeError, OSError, ValueError:
        return False


def _width() -> int:
    """The form's width: the terminal's, else COLUMNS, else 80, never more."""
    try:
        columns = os.get_terminal_size(sys.stdout.fileno()).columns
    except OSError:
        columns = _columns_env()
    return min(max(columns, 1), log_view.STANDARD_WIDTH)


def _columns_env() -> int:
    """COLUMNS as a number, or the standard width when it is not one."""
    raw = os.environ.get("COLUMNS", "")
    try:
        return int(raw)
    except ValueError:
        return log_view.STANDARD_WIDTH


def _project(records: Sequence[LogRecord]) -> str:
    """The project the view shows: the newest record that names one."""
    for record in reversed(records):
        if record.project:
            return str(record.project)
    return _PROJECT_DEFAULT


def _names_utf8() -> bool:
    """Whether the locale names UTF-8: LC_ALL, else LC_CTYPE, else LANG."""
    for name in ("LC_ALL", "LC_CTYPE", "LANG"):
        value = os.environ.get(name, "")
        if value:
            lowered = value.lower()
            return "utf-8" in lowered or "utf8" in lowered
    return False
