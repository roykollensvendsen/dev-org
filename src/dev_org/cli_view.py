"""The shared vocabulary of every command-line view (CLI-R14 to CLI-R20).

A view is the text a command shows a person: the overview, one issue, what is
next, the log, the tmux list. They all answer the same questions the same way,
so the answers live here once:

- How wide may a line be, and what is the narrow form? (CLI-R14)
- What is a state's mark and its word, and when may it have colour? (CLI-R15)
- How are a clock time, an age, a duration and a limit written? (CLI-R16)
- What is true when a source was lost, or when only the engine spoke?
  (CLI-R17 to CLI-R20)

This module is the surface: it knows the terminal, the locale and the clock,
never the organisation. It has no state of its own, so every command may
import it without a cycle, and a test can hand it a stream, an environment and
a moment of its own.

The vocabulary page (``spec/vocabulary.md``) defines the words, marks and
colours; the command-line page defines the rules. Where this module and the
pages disagree, the pages are right.
"""

from __future__ import annotations

import os
import sys
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from typing import TextIO

#: The standard form: a view fits 80 columns.
STANDARD_WIDTH = 80
#: The narrow form: the same view, drawn for a phone.
NARROW_WIDTH = 40

#: After ten minutes without a sign of life, an attempt is quiet, not running.
QUIET_AFTER = timedelta(minutes=10)
#: A source is stale after two looks at the default 60-second interval.
STALE_AFTER = timedelta(seconds=120)

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

MINUTE = 60
HOUR = 60 * MINUTE


# --------------------------------------------------------------------------
# Width: how wide a view may be, and how a title is cut or a line wrapped
# --------------------------------------------------------------------------


def view_width(
    *,
    stream: TextIO | None = None,
    narrow: bool = False,
    columns: int | None = None,
    environ: Mapping[str, str] | None = None,
) -> int:
    """The width a view is drawn at: 80, or 40 for the narrow form (CLI-R14).

    The width is the terminal's when stdout is one, else ``COLUMNS``, else 80,
    and never more than 80. A width under 80, or ``narrow`` (``--narrow``),
    asks for the narrow form, which is always 40 columns even on a narrower
    screen: it is the same view, drawn for a phone.
    """
    if narrow:
        return NARROW_WIDTH
    env = os.environ if environ is None else environ
    width = columns
    if width is None:
        width = _terminal_columns(sys.stdout if stream is None else stream)
    if width is None:
        width = _columns_from_environment(env)
    if width is None:
        width = STANDARD_WIDTH
    width = min(width, STANDARD_WIDTH)
    return NARROW_WIDTH if width < STANDARD_WIDTH else STANDARD_WIDTH


def _terminal_columns(stream: TextIO) -> int | None:
    """The terminal's own width, when the stream is a terminal."""
    try:
        if not stream.isatty():
            return None
        return os.get_terminal_size(stream.fileno()).columns
    except AttributeError, OSError, ValueError:
        return None


def _columns_from_environment(environ: Mapping[str, str]) -> int | None:
    """``COLUMNS`` when it holds a positive number, else nothing."""
    raw = environ.get("COLUMNS")
    try:
        value = int(raw) if raw is not None else 0
    except ValueError:
        return None
    return value if value > 0 else None


def display_width(text: str) -> int:
    """The columns text takes.

    A mark and ``…`` take one column, as a UTF-8 terminal draws them with the
    usual narrow setting; a wide East Asian character takes two and a
    combining mark none, so a title is cut where it really ends.
    """
    width = 0
    for char in text:
        if unicodedata.combining(char):
            continue
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return width


def cut(text: str, width: int, *, ascii_marks: bool = False) -> str:
    """A title cut to fit a list: trailing spaces dropped, an ellipsis at the end.

    A title that fits is only stripped; one that does not keeps one column
    less than the width and ends with ``…`` (CLI-R14). Where the locale is not
    UTF-8 it keeps three columns less and ends with ``...`` (CLI-R15).
    """
    if width <= 0:
        return ""
    text = text.rstrip()
    if display_width(text) <= width:
        return text
    ellipsis = "..." if ascii_marks else "…"
    room = max(width - len(ellipsis), 0)
    return _take_columns(text, room).rstrip() + ellipsis


def wrap(text: str, width: int, *, indent: int = 0) -> list[str]:
    """Text wrapped at the last space that fits, later lines indented.

    ``indent`` is where a continued line starts: under the first character of
    the text it continues (CLI-R14). A word longer than the room is broken at
    the edge (LOG-R15), never dropped.
    """
    if width <= 0:
        return []
    lines: list[str] = []
    prefix = ""
    room = width
    current = ""
    for piece in text.split():
        remaining = piece
        while remaining:
            separator = " " if current else ""
            if display_width(current) + len(separator) + display_width(remaining) <= room:
                current += separator + remaining
                break
            if current:
                lines.append(prefix + current)
                current = ""
                prefix = " " * indent
                room = width - indent
                continue
            head = _take_columns(remaining, room)
            if not head:  # a room too small for one character
                break
            lines.append(prefix + head)
            remaining = remaining[len(head) :]
            prefix = " " * indent
            room = width - indent
    if current:
        lines.append(prefix + current)
    return lines or [prefix]


def _take_columns(text: str, room: int) -> str:
    """The longest start of text that fits in room columns."""
    kept: list[str] = []
    used = 0
    for char in text:
        width = (
            0
            if unicodedata.combining(char)
            else (2 if unicodedata.east_asian_width(char) in ("W", "F") else 1)
        )
        if used + width > room:
            break
        kept.append(char)
        used += width
    return "".join(kept)


# --------------------------------------------------------------------------
# Marks: every state is its mark and its word, colour only adds
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Mark:
    """One state of the vocabulary: its word, both scripts' marks, its colour."""

    state: str
    word: str
    utf8: str
    ascii: str
    colour: str


MARKS: tuple[Mark, ...] = (
    Mark("waiting", "waiting", "…", ".", "grey"),
    Mark("ready", "ready", "○", "o", "grey"),
    Mark("running", "running", "●", "*", "blue"),
    Mark("quiet", "quiet", "‖", "=", "amber"),
    Mark("checking", "checking", "◷", "~", "cyan"),
    Mark("needs you", "needs you", "?", "?", "yellow"),
    Mark("partial", "partial", "◐", "%", "amber"),
    Mark("failed", "failed", "✗", "x", "red"),
    Mark("done", "done", "✓", "v", "green"),
)

_BY_STATE = {mark.state: mark for mark in MARKS}

#: The ANSI code of each colour the vocabulary names.
COLOURS = {
    "grey": "90",
    "blue": "34",
    "amber": "33",
    "cyan": "36",
    "yellow": "93",
    "red": "31",
    "green": "32",
}


def mark_for(state: str) -> Mark:
    """The vocabulary entry for a state, by its word or its alias."""
    key = " ".join(state.replace("-", " ").replace("_", " ").lower().split())
    try:
        return _BY_STATE[key]
    except KeyError:
        msg = f"unknown state {state!r}; the vocabulary has {sorted(_BY_STATE)}"
        raise KeyError(msg) from None


def mark(state: str, *, ascii_marks: bool = False) -> str:
    """A state's mark: ``●`` for running, or ``*`` where the locale is not UTF-8."""
    entry = mark_for(state)
    return entry.ascii if ascii_marks else entry.utf8


def state_word(state: str) -> str:
    """A state's word, so no fact lives only in a mark or a colour (CLI-R15)."""
    return mark_for(state).word


def state_label(state: str, *, ascii_marks: bool = False, colour: bool = False) -> str:
    """The mark and the word together, the unit every view shows a state as.

    Colour wraps the mark only, and only when the caller found it allowed; the
    word is never coloured away. The mark and the word are never cut (the
    vocabulary): a narrow view cuts what follows them instead.
    """
    entry = mark_for(state)
    drawn = entry.ascii if ascii_marks else entry.utf8
    if colour:
        drawn = paint(drawn, entry.colour, enabled=True)
    return f"{drawn} {entry.word}"


def colour_allowed(*, stream: TextIO | None = None, environ: Mapping[str, str] | None = None) -> bool:
    """Colour only on a terminal, and never when ``NO_COLOR`` is set (CLI-R15)."""
    env = os.environ if environ is None else environ
    if "NO_COLOR" in env:
        return False
    target = sys.stdout if stream is None else stream
    try:
        return bool(target.isatty())
    except AttributeError:
        return False


def paint(text: str, colour: str, *, enabled: bool) -> str:
    """Text in one of the vocabulary's colours, or unchanged when not allowed."""
    code = COLOURS.get(colour)
    if not enabled or code is None:
        return text
    return f"\033[{code}m{text}\033[0m"


def names_utf8(environ: Mapping[str, str] | None = None) -> bool:
    """Whether ``LC_ALL``, else ``LC_CTYPE``, else ``LANG`` names UTF-8."""
    env = os.environ if environ is None else environ
    for key in ("LC_ALL", "LC_CTYPE", "LANG"):
        value = env.get(key)
        if value:
            lowered = value.lower()
            return "utf-8" in lowered or "utf8" in lowered
    return False


def ascii_marks(environ: Mapping[str, str] | None = None) -> bool:
    """The ASCII marks are used where the locale does not name UTF-8 (CLI-R15)."""
    return not names_utf8(environ)


# --------------------------------------------------------------------------
# Times: a clock, an age, a duration, a limit, another day
# --------------------------------------------------------------------------


def local(moment: datetime) -> datetime:
    """A moment in the operator's own time; a naive one is already local."""
    return moment.astimezone()


def clock(moment: datetime) -> str:
    """``HH:MM`` in local time (CLI-R16)."""
    return local(moment).strftime("%H:%M")


def clock_seconds(moment: datetime) -> str:
    """``HH:MM:SS``, for a view that redraws itself in place."""
    return local(moment).strftime("%H:%M:%S")


def zone_name(moment: datetime) -> str:
    """The zone abbreviation in force: ``CET`` in winter, ``CEST`` in summer."""
    return local(moment).tzname() or ""


def read_line(what: str, moment: datetime) -> str:
    """The second line of a view: what was read, and when, with the zone once."""
    zone = zone_name(moment)
    when = f"{clock(moment)} {zone}".strip()
    return f"{what}, read {when}"


def age(seconds: float) -> str:
    """An age with one unit, cut down: ``20s ago``, ``41m ago``, ``3h ago``."""
    whole = max(int(seconds), 0)
    if whole < MINUTE:
        return f"{whole}s ago"
    if whole < HOUR:
        return f"{whole // MINUTE}m ago"
    return f"{whole // HOUR}h ago"


def duration(seconds: float) -> str:
    """A duration with its two largest units: ``38s``, ``9m 58s``, ``1h 05m``."""
    whole = max(int(seconds), 0)
    hours, rest = divmod(whole, HOUR)
    minutes, secs = divmod(rest, MINUTE)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def limit(seconds: float) -> str:
    """A limit keeps its own unit: ``of 30m``, ``of 1h``, ``of 90s``."""
    whole = max(int(seconds), 0)
    if whole and whole % HOUR == 0:
        return f"{whole // HOUR}h"
    if whole % MINUTE == 0:
        return f"{whole // MINUTE}m"
    return f"{whole}s"


def date(moment: datetime) -> str:
    """A date alone: ``2 Dec 2026``."""
    local_moment = local(moment)
    return f"{local_moment.day} {MONTHS[local_moment.month - 1]} {local_moment.year}"


def day(moment: datetime, *, now: datetime) -> str:
    """The day alone, for line two of an issue: ``today``, ``yesterday``, ``30 Nov``."""
    moment_day = local(moment).date()
    today = local(now).date()
    if moment_day == today:
        return "today"
    if moment_day == today - timedelta(days=1):
        return "yesterday"
    return f"{moment_day.day} {MONTHS[moment_day.month - 1]}"


def moment_short(moment: datetime, *, now: datetime) -> str:
    """A moment in a ``show`` row: ``09:31``, ``yesterday 16:40``, ``30 Nov 16:40``.

    A moment of another year keeps its year, so the oldest rows stay distinct.
    """
    local_moment = local(moment)
    today = local(now).date()
    when = clock(moment)
    if local_moment.date() == today:
        return when
    if local_moment.date() == today - timedelta(days=1):
        return f"yesterday {when}"
    if local_moment.year != today.year:
        return f"{local_moment.day} {MONTHS[local_moment.month - 1]} {local_moment.year} {when}"
    return f"{local_moment.day} {MONTHS[local_moment.month - 1]} {when}"


# --------------------------------------------------------------------------
# Truth: what was read, what was lost, and what only the engine said
# --------------------------------------------------------------------------


class SourceState(StrEnum):
    """The three states a source of a view is in (the vocabulary)."""

    OK = "ok"
    STALE = "stale"
    UNREACHABLE = "unreachable"


@dataclass(frozen=True)
class Source:
    """One source a view reads: the board, the log or the engine.

    ``read_at`` is its last good read, named when it is stale. ``since`` and
    ``reason`` say since when and why it cannot be read, named when it is
    unreachable.
    """

    name: str
    state: SourceState = SourceState.OK
    read_at: datetime | None = None
    since: datetime | None = None
    reason: str | None = None

    def effective_state(self, *, now: datetime) -> SourceState:
        """Its state now: unreachable wins, else stale past two looks (CLI-R17)."""
        if self.state is SourceState.UNREACHABLE:
            return SourceState.UNREACHABLE
        if self.read_at is not None and now - self.read_at > STALE_AFTER:
            return SourceState.STALE
        return self.state

    def is_ok(self, *, now: datetime | None = None) -> bool:
        """Whether the source answered recently."""
        moment = now or datetime.now().astimezone()
        return self.effective_state(now=moment) is SourceState.OK


@dataclass(frozen=True)
class Loop:
    """What the loop is doing: running, stopped by the operator, paused, lost."""

    state: str = "running"
    at: datetime | None = None
    cause: str | None = None


# --------------------------------------------------------------------------
# The machine form: every read view as one versioned JSON document (P14)
# --------------------------------------------------------------------------

#: The one format every read view's ``--json`` carries (P14, P7). A field is
#: only ever added under this name; a change that removes or renames one
#: takes the next version.
VIEW_FORMAT = "dev-org.view.v1"


def view_document(view: str, *, read_at: datetime, body: Mapping[str, object]) -> dict[str, object]:
    """One read view as a ``dev-org.view.v1`` document.

    ``view`` names the screen (``status``, ``needs``, ``places``); ``body``
    is the view model's own facts, the same ones its text lines are drawn
    from. The format and the view lead, so a reader can tell the shape before
    it reads further.
    """
    return {"format": VIEW_FORMAT, "view": view, "read_at": moment_iso(read_at), **body}


def moment_iso(moment: datetime | None) -> str | None:
    """A moment in a view document: ISO 8601 in UTC, or None when unknown."""
    if moment is None:
        return None
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def source_document(source: Source, *, now: datetime) -> dict[str, object]:
    """One source of a view as the document names it: its state and why."""
    return {
        "name": source.name,
        "state": str(source.effective_state(now=now)),
        "read_at": moment_iso(source.read_at),
        "reason": source.reason,
    }


def source_lines(source: Source, *, now: datetime | None = None) -> list[str]:
    """The header lines of one source that is not ok; an ok one is silent.

    A stale source names its last good read (or its age, when no read is
    known); an unreachable one names since when, and its cause on the next
    line (CLI-R17).
    """
    moment = now or datetime.now().astimezone()
    state = source.effective_state(now=moment)
    if state is SourceState.OK:
        return []
    if state is SourceState.STALE:
        if source.read_at is not None:
            return [f"{source.name} stale, read {clock(source.read_at)}"]
        return [f"{source.name} stale"]
    line = f"{source.name} unreachable"
    if source.since is not None:
        line += f" since {clock(source.since)}"
    lines = [line + ":"]
    if source.reason:
        lines.append(source.reason)
    return lines


def loop_lines(loop: Loop) -> list[str]:
    """The loop's own line(s) of the header, in the words of CLI-R17."""
    if loop.state == "stopped":
        when = f" at {clock(loop.at)}" if loop.at is not None else ""
        return [f"loop stopped{when}, as you asked"]
    if loop.state == "paused":
        when = f" since {clock(loop.at)}" if loop.at is not None else ""
        lines = [f"loop paused{when}:"]
        if loop.cause:
            lines.append(loop.cause)
        return lines
    if loop.state == "lost":
        when = clock(loop.at) if loop.at is not None else "unknown"
        return [f"the loop ended at {when} without a stop"]
    return ["loop running"]


def header(
    loop: Loop,
    sources: Iterable[Source],
    *,
    now: datetime | None = None,
    command: bool = True,
) -> list[str]:
    """The lines under a view's read line: the loop, then each source (CLI-R17).

    First the loop. Then a command when it is needed and the view does not
    hold it elsewhere: ``dev-org start`` for a stopped or lost loop. Then the
    sources that are ok, on the loop's own line while it runs, else on a line
    of their own. Then every other source, with its cause.
    """
    sources = list(sources)
    moment = now or datetime.now().astimezone()
    lines = loop_lines(loop)
    if command and loop.state in ("stopped", "lost"):
        lines.append("  dev-org start")
    ok = [source.name for source in sources if source.is_ok(now=moment)]
    if ok:
        summary = ", ".join(ok) + " ok"
        if loop.state == "running":
            lines[0] += "; " + summary
        else:
            lines.append(summary)
    for source in sources:
        lines.extend(source_lines(source, now=now))
    return lines


def alarm(
    needs: int,
    *,
    loop: Loop | None = None,
    sources: Iterable[Source] = (),
    complete: bool = True,
    now: datetime | None = None,
) -> str:
    """Line 1 of an overview: the alarm that holds first, then the count.

    The alarm list is closed (CLI-R9): ``LOOP LOST:``, ``LOOP PAUSED:``,
    ``LOG DOWN:``, ``loop stopped:``. An alarm is in capitals, a state the
    operator chose in small letters. A count that may be too low reads
    ``at least N`` (CLI-R18).
    """
    sources = list(sources)
    moment = now or datetime.now().astimezone()
    log_down = any(source.name == "log" and not source.is_ok(now=moment) for source in sources)
    if loop is not None and loop.state == "lost":
        lead = "LOOP LOST: "
    elif loop is not None and loop.state == "paused":
        lead = "LOOP PAUSED: "
    elif log_down:
        lead = "LOG DOWN: "
    elif loop is not None and loop.state == "stopped":
        lead = "loop stopped: "
    else:
        lead = ""
    return lead + needed_count(needs, complete=complete)


#: The check a stuck durable log gives the operator (t-GH-614).
_LOG_CHECK_COMMAND = "pg_isready; if the server is down, restart postgresql"


def degraded_announcement(*, component: str, why: str, check: str, note: str) -> list[str]:
    """The prominent banner a degraded view opens with, one shape for every command.

    A command that falls back (its durable log unreachable, a partial history,
    a missing source) announces it here, before its rows: the problem line
    names the failed component and the cause, the next line gives the check
    command, and the note says the rows below are partial or stale so a reader
    never mistakes a degraded mode for the normal form (t-GH-614). The banner
    is a surface fact — it names what the source could not say, never how an
    adapter reads it — so it lives with the vocabulary every view shares.
    """
    return [
        f"degraded: {component} — {why}.",
        "  " + f"check: {check}",
        "  " + note,
    ]


def degraded_log_banner(*, note: str) -> list[str]:
    """The banner a view opens with when the durable log cannot be read.

    Every read view with a log fallback announces the same banner here, in the
    same place and shape, so a broken durable log (here a crashed PostgreSQL,
    the `pg_isready` reach health check) is named loudly and never dressed as a
    healthy view (t-GH-614).
    """
    return degraded_announcement(
        component="the durable log (PostgreSQL)",
        why="it cannot be read",
        check=_LOG_CHECK_COMMAND,
        note=note,
    )


def needed_count(count: int, *, complete: bool = True) -> str:
    """``2 need you``, ``1 needs you``, or ``at least 2 need you`` when unsure."""
    number = str(count) if complete else f"at least {count}"
    return f"{number} {'needs' if count == 1 else 'need'} you"


def unknown(since: datetime | None = None) -> str:
    """A fact only a lost source knows: ``unknown since 09:28``, never zero."""
    return f"unknown since {clock(since)}" if since is not None else "unknown"


def at_least(count: int) -> str:
    """A count that may be too low: ``at least 2``."""
    return f"at least {count}"


def claimed(text: str) -> str:
    """What only the engine reported, marked as its claim (CLI-R19)."""
    return f"{text} (claimed)"


def liveness(
    *,
    in_flight: bool,
    last_sign: datetime | None,
    now: datetime,
) -> str:
    """An issue's state from what is known: running, quiet or ended (CLI-R20).

    An attempt is running only while it is in flight: from started until its
    pull request opens or it ends. After ten minutes without a sign of life it
    is quiet, though nothing is stopped.
    """
    if not in_flight:
        return "ended"
    if last_sign is not None and now - last_sign >= QUIET_AFTER:
        return "quiet"
    return "running"


__all__ = [
    "COLOURS",
    "MARKS",
    "MONTHS",
    "NARROW_WIDTH",
    "QUIET_AFTER",
    "STALE_AFTER",
    "STANDARD_WIDTH",
    "VIEW_FORMAT",
    "Loop",
    "Mark",
    "Source",
    "SourceState",
    "age",
    "alarm",
    "ascii_marks",
    "at_least",
    "claimed",
    "clock",
    "clock_seconds",
    "colour_allowed",
    "cut",
    "date",
    "day",
    "degraded_announcement",
    "degraded_log_banner",
    "display_width",
    "duration",
    "header",
    "limit",
    "liveness",
    "local",
    "loop_lines",
    "mark",
    "mark_for",
    "moment_iso",
    "moment_short",
    "names_utf8",
    "needed_count",
    "paint",
    "read_line",
    "source_document",
    "source_lines",
    "state_label",
    "state_word",
    "unknown",
    "view_document",
    "view_width",
    "wrap",
    "zone_name",
]
