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

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING

# The width, locale, clock and degraded-banner helpers live in a module of
# their own that imports nothing from dev-org, shared with the follow view
# (issue #2160, issue #4203); they are offered here under their old names.
from dev_org.foundation.support.text_fit import (
    NARROW_WIDTH,
    STANDARD_WIDTH,
    ascii_marks,
    clock,
    clock_seconds,
    colour_allowed,
    cut,
    degraded_announcement,
    degraded_log_banner,
    display_width,
    duration,
    local,
    names_utf8,
    view_width,
    wrap,
    zone_name,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping


#: After ten minutes without a sign of life, an attempt is quiet, not running.
QUIET_AFTER = timedelta(minutes=10)
#: A source is stale after two looks at the default 60-second interval.
STALE_AFTER = timedelta(seconds=120)


def stale_after(look_every_s: float) -> timedelta:
    """How old a source's last good read may be before it is stale: two looks (CLI-R17, DEL-R11)."""
    return timedelta(seconds=2 * look_every_s)


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

MINUTE = 60
HOUR = 60 * MINUTE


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


def paint(text: str, colour: str, *, enabled: bool) -> str:
    """Text in one of the vocabulary's colours, or unchanged when not allowed."""
    code = COLOURS.get(colour)
    if not enabled or code is None:
        return text
    return f"\033[{code}m{text}\033[0m"


# --------------------------------------------------------------------------
# Times: a clock, an age, a duration, a limit, another day
# --------------------------------------------------------------------------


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
    unreachable. ``stale_after`` is two looks of the settings' look interval.
    """

    name: str
    state: SourceState = SourceState.OK
    read_at: datetime | None = None
    since: datetime | None = None
    reason: str | None = None
    stale_after: timedelta = STALE_AFTER

    def effective_state(self, *, now: datetime) -> SourceState:
        """Its state now: unreachable wins, else stale past two looks (CLI-R17)."""
        if self.state is SourceState.UNREACHABLE:
            return SourceState.UNREACHABLE
        if self.read_at is not None and now - self.read_at > self.stale_after:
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
        return [f"loop stopped{when}, as you asked", *([loop.cause] if loop.cause else [])]
    if loop.state == "paused":
        when = f" since {clock(loop.at)}" if loop.at is not None else ""
        lines = [f"loop paused{when}:"]
        if loop.cause:
            lines.append(loop.cause)
        return lines
    if loop.state == "lost":
        when = clock(loop.at) if loop.at is not None else "unknown"
        return [f"the loop ended at {when} without a stop"]
    return ["loop running", *([loop.cause] if loop.cause else [])]


def header(
    loop: Loop,
    sources: Iterable[Source],
    *,
    now: datetime | None = None,
    command: bool = True,
) -> list[str]:
    """The lines under a view's read line: the loop, then each source (CLI-R17).

    First the loop. Then the sources that are ok, on the loop's own line
    while it runs, else on a line of their own. Then every other source, with
    its cause. Last a command when it is needed and the view does not hold it
    elsewhere: ``dev-org start`` for a stopped or lost loop.
    """
    sources = list(sources)
    moment = now or datetime.now().astimezone()
    lines = loop_lines(loop)
    ok = [source.name for source in sources if source.is_ok(now=moment)]
    if ok:
        summary = ", ".join(ok) + " ok"
        if loop.state == "running":
            lines[0] += "; " + summary
        else:
            lines.append(summary)
    for source in sources:
        lines.extend(source_lines(source, now=now))
    if command and loop.state in ("stopped", "lost"):
        lines.append(_restart_command(loop))
    return lines


def _restart_command(loop: Loop) -> str:
    """The command that runs a stopped or lost loop again: a stop with a cause is a pause (issue #6640)."""
    if loop.state == "stopped" and loop.cause:
        return "  dev-org resume"
    return "  dev-org start"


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
    moment = now or datetime.now().astimezone()
    raised = {"lost", "paused", "stopped"} & {loop.state} if loop is not None else set()
    if _log_down(sources, moment):
        raised.add("log down")
    lead = next((text for name, text in ALARMS if name in raised), "")
    return lead + needed_count(needs, complete=complete)


# The alarms of line 1, the most serious first: the first one raised leads.
ALARMS = (
    ("lost", "LOOP LOST: "),
    ("paused", "LOOP PAUSED: "),
    ("log down", "LOG DOWN: "),
    ("stopped", "loop stopped: "),
)


def _log_down(sources: Iterable[Source], moment: datetime) -> bool:
    """Whether the log source is known and not working at ``moment``."""
    return any(source.name == "log" and not source.is_ok(now=moment) for source in sources)


def needed_count(count: int, *, complete: bool = True) -> str:
    """``2 need you``, ``1 needs you``, or ``at least 2 need you`` when unsure."""
    number = str(count) if complete else f"at least {count}"
    return f"{number} {'needs' if count == 1 else 'need'} you"


def needs_you_line(count: int) -> str:
    """The closing line of ``answer``, ``approve`` and ``stop``: ``N need you now``, 0 too (CLI-R25)."""
    return f"{needed_count(count)} now"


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
    "needs_you_line",
    "paint",
    "read_line",
    "source_document",
    "source_lines",
    "stale_after",
    "state_label",
    "state_word",
    "unknown",
    "view_document",
    "view_width",
    "wrap",
    "zone_name",
]
