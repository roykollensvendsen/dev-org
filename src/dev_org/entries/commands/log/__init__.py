"""The ``log`` command: the log page, its filters, its follow and its JSON.

The page itself is built by :mod:`dev_org.core.observe.views.views.log_view` from the records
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
from datetime import UTC, datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from dev_org.core.observe.log.log_door import (
    FileLogStore,
    LogError,
    LogReadRefusedError,
    LogRecord,
    LogTail,
    log_view,
)
from dev_org.entries.cli import cli_shell
from dev_org.entries.commands.log import log_follow
from dev_org.entries.commands.log.log_follow import FollowSettings, Window
from dev_org.foundation.state import forms
from dev_org.foundation.state.local_api_client import request
from dev_org.foundation.support.profile import hub_client_token
from dev_org.service.journal.sinks.records import log_store
from dev_org.service.loop import cli_errors

if TYPE_CHECKING:
    import argparse
    from collections.abc import Sequence
    from pathlib import Path

#: How many records one request to the hub asks for; the hub gives at most this many.
HUB_PAGE = 500

#: The project a view of an empty log names: the repository this program
#: delivers on, as every command that takes one defaults to it.
_PROJECT_DEFAULT = "roykollensvendsen/dev-org"

#: How often ``--follow`` re-reads the store (LOG-R19); the loop lives in
#: :mod:`dev_org.commands.log_follow`.
POLL_S = log_follow.POLL_S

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
    reading until Ctrl-C, which ends it with 130, or with 3 while the
    log cannot be read (LOG-R19); --json prints the events as records, one object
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
    window = _window(args)
    follow = bool(getattr(args, "follow", False))
    # The line is checked before the store is reached (the exit-code table):
    # a typed-wrong window never costs a read.
    _check_window(args, window, follow=follow)
    token = hub_client_token()
    if token is not None:
        # A client that is not the hub reads only through the hub (CLI-R40).
        return _through_hub(args, window, token, follow=follow)
    store = log_store()
    # A follow reads the store through the tail it keeps polling, so its
    # first look is the only whole read (issue #6400).
    tail = LogTail(store.store_path) if follow else None
    records = _read(store, tail)
    if getattr(args, "json", False):
        return _json(store, records, window, tail=tail)
    settings = _follow_settings(args, records, window)
    if tail is not None:
        return log_follow.follow_view(store, records, settings, tail=tail)
    # The same page a follow opens with, so the two never differ (LOG-R19).
    log_follow.print_page(store, records, settings, until=window.until)
    return int(cli_shell.Exit.OK)


def _through_hub(args: argparse.Namespace, window: Window, token: str, *, follow: bool) -> int:
    """The same page, or the same ``--json`` lines, read through the hub's socket."""
    if follow:
        raise cli_shell.usage(
            "--follow is not built through the hub yet",
            why="a client reads the log only through the hub, and the hub serves no follow yet",
            next_step="dev-org log",
        )
    records = read_through_hub(token, forms.api_socket_path())
    if getattr(args, "json", False):
        _json_rows(records, window)
        return int(cli_shell.Exit.OK)
    settings = _follow_settings(args, records, window)
    log_follow.print_records(records, settings, until=window.until, kept=0)
    return int(cli_shell.Exit.OK)


def read_through_hub(token: str, path: Path) -> list[LogRecord]:
    """Every record of the hub's log page, oldest first, a page at a time (CLI-R40).

    A session holds a token, never the store's address or password, so it
    asks the hub's socket at ``path`` for the records the hub would print.
    """
    records: list[LogRecord] = []
    while True:
        page = _hub_page(path, token, start=len(records))
        records.extend(LogRecord.from_dict(item) for item in page if isinstance(item, dict))
        if len(page) < HUB_PAGE:
            return records


def _hub_page(path: Path, token: str, *, start: int) -> list[Any]:
    """One page from ``start``: exit 3 naming the socket when unreachable, exit 4 when refused."""
    try:
        reply = request(path, "events", token, log=True, start=start, limit=HUB_PAGE)
    except (OSError, ValueError) as error:
        raise cli_shell.unreachable(
            "the log cannot be read through the hub",
            why=f"the hub's socket {path} cannot be reached: {error}",
            next_step="on the hub, run: dev-org api serve",
        ) from None
    if reply.get("refused"):
        raise cli_shell.not_allowed(
            "the hub refused to show the log",
            why=f"token check: {reply.get('error')}",
            next_step="ask the operator for a session token from dev-org login",
        )
    result = reply.get("result")
    if not reply.get("ok") or not isinstance(result, list):
        raise cli_shell.unreachable(
            "the log cannot be read through the hub",
            why=f"the hub's socket {path} answered: {reply.get('error') or 'no records'}",
            next_step="on the hub, run: dev-org doctor",
        )
    return result


def _window(args: argparse.Namespace) -> Window:
    """The question typed on the line: the issue and the --since/--until window."""
    typed_issue = getattr(args, "issue", None)
    issue = None if typed_issue is None else cli_shell.issue_arg(typed_issue, command="log")
    now = datetime.now().astimezone()
    since = _parse_time(getattr(args, "since", None), "--since", now=now)
    until = _parse_time(getattr(args, "until", None), "--until", now=now)
    return Window(issue=issue, since=since, until=until)


def _check_window(args: argparse.Namespace, window: Window, *, follow: bool) -> None:
    """Refuse a window that cannot stand: --until with --follow, or an empty one."""
    if window.until is None:
        return
    if follow:
        raise cli_shell.usage(
            "--follow cannot take --until",
            why="following keeps reading after --until ends, so the two cannot stand together",
            next_step="dev-org log --help",
        )
    if window.since is not None and window.until < window.since:
        raise cli_shell.usage(
            f"--until {getattr(args, 'until', None)} is before --since {getattr(args, 'since', None)}",
            why="the window would be empty: --until ends before --since begins",
            next_step="dev-org log --help",
        )


def _read(store: FileLogStore, tail: LogTail | None = None) -> list[LogRecord]:
    """Every record of the store, or the error of an unreadable log (LOG-R8).

    A follow's ``tail`` reads the store and remembers how far it read.
    """
    try:
        records = store.read_all() if tail is None else tail.read()
    except LogReadRefusedError as error:
        # A refused read is the third answer of CLI-R8: an error and exit 4.
        raise _refused(error) from None
    except LogError as error:
        # The page of an unreadable log is the error itself (LOG-R8): only
        # the error of CLI-R18, and the exit code 3.
        raise _unreadable(store, error) from None
    # A torn tail — a final line a kill left with no trailing newline — is
    # skipped by the reader, which warns once and reads the rest (LOG-R32).
    if store.torn_tail_dropped:
        cli_shell.warning("the log ends with a line that cannot be read; the events before it are shown")
    return list(records)


def _follow_settings(
    args: argparse.Namespace, records: Sequence[LogRecord], window: Window
) -> FollowSettings:
    """The page's form for this reading: project, time, width, colour and marks."""
    narrow = bool(getattr(args, "narrow", False)) or _width() < log_view.STANDARD_WIDTH
    return FollowSettings(
        issue=window.issue,
        since=window.since,
        project=_project(records),
        read_at=datetime.now(UTC).astimezone(),
        narrow=narrow,
        color=log_follow.is_terminal() and "NO_COLOR" not in os.environ,
        utf8=_names_utf8(),
    )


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


def _refused(error: LogReadRefusedError) -> cli_shell.CliError:
    """The answer when the system refuses this user the log (CLI-R8, exit 4)."""
    return cli_errors.read_refused(
        "the log",
        level="file access",
        reason=str(error),
        allow="run it as the user that owns the log store",
    )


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


def _json(store: FileLogStore, records: Sequence[LogRecord], window: Window, *, tail: LogTail | None) -> int:
    """``--json``: the same events in the same order, one object per line (LOG-R21).

    Nothing else goes to stdout: no header, no day line, no fold, no live
    line. With ``--follow`` it is a stream: new events are appended as
    objects as they reach the store; a follow's ``tail`` reads them.
    """
    if tail is not None:
        return log_follow.follow_json(store, records, window, tail=tail)
    _json_rows(records, window)
    return int(cli_shell.Exit.OK)


def _json_rows(records: Sequence[LogRecord], window: Window) -> None:
    """The window's events, one ``dev-org.event.v1`` object per line (LOG-R21)."""
    rows, _hidden = log_view.selection(records, issue=window.issue, since=window.since, until=window.until)
    for record in rows:
        cli_shell.result(record.to_json_line())


def _error_object(error: cli_shell.CliError) -> None:
    """One ``dev-org.error.v1`` object on stderr (LOG-R21, CLI-R35)."""
    cli_shell.progress(json.dumps(cli_shell.error_object(error), ensure_ascii=False))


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
