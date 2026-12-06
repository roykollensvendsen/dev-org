"""The printed log page: one event, one line, four columns, at any width.

The store holds records (:mod:`dev_org.core.log`); this module turns them
into the page the operator reads (LOG-R10 to LOG-R15):

- Every event is one line of at most 80 columns in four columns with two
  spaces between them: time, issue, a word from the closed catalogue, the
  text. The issue column is as wide as the widest issue number in view,
  with its ``#``, and never narrower than 3; a wider column moves the word
  and the text right by the difference. The narrow form fits 40 columns:
  the first line of an event holds time, issue and word at the same places
  as at 80, and the text and every detail line follow below it, two
  columns in.
- Every view opens with two lines. A whole-log view's line 1 is the first
  line of ``dev-org status``: the count of what needs the operator, with
  the first alarm that holds in front. A one-issue view's line 1 is the
  issue as ``dev-org show`` names it: mark, number and title. Line 2 names
  the project, the time of reading and the zone, once.
- The word column holds only the words of the catalogue or ``unknown
  event``; exactly seven words are in capitals. Times are local on screen
  and UTC in the record; a day line stands before the first event and
  again wherever the local date changes.
- No text is lost to the width: a title or a commit subject that does not
  fit is cut after its last whole word and ends in an ellipsis, and any
  other text wraps at a space. A ``next:`` line is never cut or wrapped.

This module is core policy: it knows the record contract and the page's
rules, never a store, a terminal or an engine. The reading, the zone, the
width decision and the colour decision are the caller's, and every one of
them is an argument, so the page is proven without a terminal.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.log import QUIET_S, LogRecord, word_for

if TYPE_CHECKING:
    from datetime import date, tzinfo

#: The standard form is at most 80 columns; the narrow form at most 40,
#: even on a screen narrower than that (CLI-R14).
STANDARD_WIDTH = 80
NARROW_WIDTH = 40

#: The four columns' places (LOG-R10): the time holds columns 1 to 8, the
#: issue column starts at 11, the word column at 16 and holds 13 columns
#: (the widest catalogue word), and the text starts at 31. Two spaces sit
#: between the columns.
TIME_WIDTH = 8
GAP = "  "
ISSUE_MIN_WIDTH = 3
WORD_WIDTH = 13

#: The narrow form's text and detail lines stand two columns in (LOG-R11).
NARROW_INDENT = "  "

#: The state marks of the vocabulary, UTF-8 first and ASCII second. A mark
#: stands only in line 1; no event line carries one (LOG-R14).
MARKS: dict[str, tuple[str, str]] = {
    "waiting": ("…", "."),
    "ready": ("○", "o"),
    "running": ("●", "*"),
    "quiet": ("‖", "="),
    "checking": ("◷", "~"),
    "needs you": ("?", "?"),
    "partial": ("◐", "%"),
    "failed": ("✗", "x"),
    "done": ("✓", "v"),
}

#: The colours LOG-R14 gives the words, as the 8-colour codes. Amber has
#: no code of its own in eight colours, so it stands as yellow; colour
#: only adds, and no fact lives in it.
WORD_COLOURS: dict[str, str] = {
    "merged": "32",
    "closed": "32",
    "started": "34",
    "PR opened": "36",
    "FAILED": "31",
    "CHECKS FAILED": "31",
    "LOG DOWN": "31",
    "PARTIAL": "33",
    "QUIET": "33",
    "LOOP PAUSED": "33",
    "NEEDS YOU": "33",
}

#: The events that are not a sign of life: the quiet itself and the
#: operator's own words (the vocabulary's "sign of life").
NOT_A_SIGN_OF_LIFE = frozenset(
    {
        "delivery.quiet",
        "operator.asked",
        "operator.answered",
        "operator.said",
    }
)

#: The detail line that holds a command is never cut or wrapped (LOG-R15).
NEXT_LABEL = "next:"

#: The mark of a claimed field: the record names it in ``claimed`` and the
#: line ends in ``(claimed)``; the text itself never holds it (LOG-R21).
CLAIMED_MARK = "(claimed)"

#: The payload field that stands on its own detail line; every other
#: claimed field is named in the text (LOG-R23 gives ``used`` its line).
USED_FIELD = "used"

_SUBJECT_SUFFIX = re.compile(r" \(\d+ files?(?:, by dev-org)?\)$")


def render(  # noqa: PLR0913 - one argument per input the caller owns
    records: Sequence[LogRecord],
    *,
    project: str,
    read_at: datetime,
    issue: int | None = None,
    narrow: bool = False,
    color: bool = False,
    utf8: bool = True,
) -> list[str]:
    """The page for one question: the whole log, or one issue's events.

    Returns the lines for stdout, in order: the two opening lines, then
    the day lines and one event per line, oldest first. ``read_at`` is
    the moment of reading in the zone the page names; every event time is
    shown in that zone. ``narrow`` gives the 40-column form.
    """
    rows = [record for record in records if issue is None or record.issue == issue]
    if issue is not None and not rows:
        message = f"the log holds no events of #{issue}"
        raise ValueError(message)
    form_width = NARROW_WIDTH if narrow else STANDARD_WIDTH
    lines = _opening_lines(
        records,
        rows,
        project=project,
        read_at=read_at,
        issue=issue,
        form_width=form_width,
        utf8=utf8,
    )
    if not rows:
        lines.append("no events yet")
        return lines
    issue_width = _issue_width(rows)
    text_column = TIME_WIDTH + len(GAP) + issue_width + len(GAP) + WORD_WIDTH + len(GAP)
    room = max(form_width - text_column, 1)
    indent = " " * text_column
    day: date | None = None
    for record in rows:
        local = _local(record.occurred_at, read_at.tzinfo)
        if local is not None and (day is None or local.date() != day):
            lines.append(f"-- {local:%A} {local.day} {local:%B} {local.year} --")
            day = local.date()
        lines.extend(
            _event_lines(
                record,
                read_at=read_at,
                issue_width=issue_width,
                room=room,
                indent=indent,
                narrow=narrow,
                color=color,
                utf8=utf8,
            )
        )
    return [line.rstrip() for line in lines]


def first_line(records: Sequence[LogRecord]) -> str:
    """Line 1 of a whole-log view: the count, with the first alarm in front.

    This is the first line of ``dev-org status`` (CLI-R9): it counts what
    needs the operator, and one word may stand in front of the count, the
    first alarm that holds. ``LOOP LOST:`` needs the loop's lock and
    arrives with the loop's lifecycle; the other three hold from the log
    alone.
    """
    count = needs_you_count(records)
    counted = "1 needs you" if count == 1 else f"{count} need you"
    held = alarm(records)
    return f"{held} {counted}" if held else counted


def needs_you_count(records: Sequence[LogRecord]) -> int:
    """What needs the operator now: the open asks and a paused loop.

    Every open ``NEEDS YOU`` is one item, a partial issue among them
    through the split it asks for. The paused loop counts as one item; a
    loop the operator stopped does not count (the vocabulary).
    """
    return len(_open_asks(records)) + (1 if _pause_open(records) else 0)


def alarm(records: Sequence[LogRecord]) -> str | None:
    """The first alarm that holds in front of the count, or None.

    The list is closed (CLI-R9): ``LOOP LOST:``, ``LOOP PAUSED:``,
    ``LOG DOWN:`` or ``loop stopped:``. Three of these the log itself can
    decide; ``LOOP LOST:`` waits for the loop's lock.
    """
    if _pause_open(records):
        return "LOOP PAUSED:"
    if _down_open(records):
        return "LOG DOWN:"
    if _stop_current(records):
        return "loop stopped:"
    return None


def issue_mark(records: Sequence[LogRecord], *, read_at: datetime, utf8: bool = True) -> str:
    """The mark of one issue, from its own events alone.

    The state is the first row of the board page's table that holds
    (BOARD-R18), decided from the log where the table says "the log". The
    mark is the vocabulary's; the ASCII mark is used where the locale is
    not UTF-8 (CLI-R15).
    """
    return MARKS[issue_state(records, read_at=read_at)][0 if utf8 else 1]


def issue_state(records: Sequence[LogRecord], *, read_at: datetime) -> str:
    """The state word of one issue, from its own events (BOARD-R18).

    The first row of the board page's table that holds, in the table's
    order: done, running, quiet, partial, needs you, checking, waiting,
    failed, ready. The rows the table says "the log" decides, the log
    decides here; a row only GitHub knows is never reached, because a view
    is built from the events alone.
    """
    state = _state_of_the_course(records, read_at=read_at)
    if state is not None:
        return state
    return _state_of_the_end(records)


def _state_of_the_course(records: Sequence[LogRecord], *, read_at: datetime) -> str | None:
    """The state while the delivery stands as it is, or None when it has ended.

    The table's first rows: done, running, quiet, partial, needs you and
    checking. None when the newest attempt has ended and none of these
    holds, so the end decides the state.
    """
    if any(record.event_type in {"issue.closed", "pr.merged"} for record in records):
        # Merged, and closed or closing within the same second: done.
        return "done"
    under_way = _in_flight(records, read_at=read_at)
    if under_way in ("running", "quiet"):
        return under_way
    if _newest_outcome(records) == "partial":
        return "partial"
    if _open_asks(records):
        return "needs you"
    if under_way == "checking":
        return "checking"
    return None


def _state_of_the_end(records: Sequence[LogRecord]) -> str:
    """The state an ended delivery leaves: waiting, failed, running or ready."""
    outcome = _newest_outcome(records)
    refused = any(record.event_type == "delivery.refused" for record in records)
    if outcome == "stopped" or refused:
        return "waiting"
    if outcome == "failed":
        return "failed"
    if any(record.event_type == "delivery.picked" for record in records):
        # Picked, and the attempt is about to start: in flight.
        return "running"
    return "ready"


def _opening_lines(  # noqa: PLR0913 - one argument per input the caller owns
    records: Sequence[LogRecord],
    rows: Sequence[LogRecord],
    *,
    project: str,
    read_at: datetime,
    issue: int | None,
    form_width: int,
    utf8: bool,
) -> list[str]:
    """The two opening lines: line 1 names the question, line 2 the reading."""
    if issue is None:
        line1 = first_line(records)
    else:
        line1 = f"{issue_mark(rows, read_at=read_at, utf8=utf8)} #{issue} {_title(rows)}"
    zone = read_at.tzname() or "UTC"
    line2 = f"{project}, read {read_at:%H:%M} {zone}"
    return [_cut_title(line1, form_width, utf8=utf8), _cut_title(line2, form_width, utf8=utf8)]


def _title(rows: Sequence[LogRecord]) -> str:
    """The issue's title: the newest ``picked`` line that names it."""
    title = ""
    for record in rows:
        if record.event_type == "delivery.picked":
            named = record.payload.get("title")
            if isinstance(named, str):
                title = named
    return title


def _event_lines(  # noqa: PLR0913 - one argument per input the form owns
    record: LogRecord,
    *,
    read_at: datetime,
    issue_width: int,
    room: int,
    indent: str,
    narrow: bool,
    color: bool,
    utf8: bool,
) -> list[str]:
    """One event's lines: the event line and its detail lines, fitted."""
    word = word_for(record.event_type, record.payload)
    prefix = _prefix(record, read_at=read_at, issue_width=issue_width, word=word, color=color)
    text = _claimed_text(record)
    details = _details(record)
    if narrow:
        # The first line holds time, issue and word; the text and every
        # detail line follow below it, two columns in (LOG-R11).
        lines = [prefix]
        room_narrow = NARROW_WIDTH - len(NARROW_INDENT)
        if text:
            parts = _fit(text, room_narrow, record=record, utf8=utf8)
            lines.extend(f"{NARROW_INDENT}{part}" for part in parts)
        for detail in details:
            lines.extend(_detail_lines(detail, room_narrow, indent=NARROW_INDENT))
        return lines
    parts = _fit(text, room, record=record, utf8=utf8)
    lines = [f"{prefix}{GAP}{parts[0]}"]
    lines.extend(f"{indent}{part}" for part in parts[1:])
    for detail in details:
        lines.extend(_detail_lines(detail, room, indent=indent))
    return lines


def _prefix(record: LogRecord, *, read_at: datetime, issue_width: int, word: str, color: bool) -> str:
    """The event line's first three columns: time, issue and word."""
    local = _local(record.occurred_at, read_at.tzinfo)
    when = f"{local:%H:%M:%S}" if local is not None else "--:--:--"
    issue = f"#{record.issue}" if record.issue is not None else ""
    coloured = f"\033[{WORD_COLOURS[word]}m{word}\033[0m" if color and word in WORD_COLOURS else word
    pad = " " * max(WORD_WIDTH - len(word), 0)
    return f"{when:<{TIME_WIDTH}}{GAP}{issue.ljust(issue_width)}{GAP}{coloured}{pad}"


def _details(record: LogRecord) -> list[str]:
    """The record's detail lines, with ``used`` carrying its claim."""
    claimed_used = USED_FIELD in record.claimed and _used_reported(record.payload)
    out = []
    for detail in record.details:
        if claimed_used and detail.startswith(f"{USED_FIELD}:") and CLAIMED_MARK not in detail:
            out.append(f"{detail} {CLAIMED_MARK}")
        else:
            out.append(detail)
    return out


def _detail_lines(detail: str, room: int, *, indent: str) -> list[str]:
    """One detail line at its room; a ``next:`` line is never cut or wrapped."""
    if detail.startswith(NEXT_LABEL):
        return [f"{indent}{detail}"]
    return [f"{indent}{part}" for part in _wrap(detail, room)]


def _claimed_text(record: LogRecord) -> str:
    """The event text, ending in ``(claimed)`` when an inline field is claimed."""
    text = record.text
    inline = [name for name in record.claimed if name != USED_FIELD]
    if inline and text and CLAIMED_MARK not in text:
        text = f"{text} {CLAIMED_MARK}"
    return text


def _fit(text: str, room: int, *, record: LogRecord, utf8: bool) -> list[str]:
    """The event text at its room: cut for a title or subject, wrapped otherwise."""
    if record.event_type == "delivery.picked":
        if len(text) > room:
            return [_cut_whole_words(text, room, utf8=utf8)]
        return [text]
    if record.event_type == "work.committed":
        fitted = _fit_subject(text, room, utf8=utf8)
        if fitted is not None:
            return [fitted]
    return _wrap(text, room)


def _fit_subject(text: str, room: int, *, utf8: bool) -> str | None:
    """A commit subject cut after its last whole word, its file count kept.

    Returns None when the text is not a subject with its file count, so
    the caller wraps it like any other text.
    """
    match = _SUBJECT_SUFFIX.search(text)
    if match is None:
        return None
    if len(text) <= room:
        return text
    suffix = match.group(0)
    subject_room = room - len(suffix) - (1 if utf8 else 3)
    return f"{_cut_whole_words(text[: match.start()], max(subject_room, 0), utf8=utf8)}{suffix}"


def _used_reported(payload: Mapping[str, object]) -> bool:
    """Whether the engine reported any part of what it used."""
    used = payload.get(USED_FIELD)
    if not isinstance(used, Mapping):
        return False
    return any(used.get(part) is not None for part in ("engine_s", "tokens", "money"))


def _local(occurred_at: str, tz: tzinfo | None) -> datetime | None:
    """A record's time in the zone the page names; None when it cannot be read."""
    try:
        moment = datetime.fromisoformat(occurred_at)
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    return moment.astimezone(tz) if tz is not None else moment


def _cut_title(text: str, width: int, *, utf8: bool) -> str:
    """Line 1's cut: at the width even inside a word, ending in an ellipsis."""
    if len(text) <= width:
        return text
    ellipsis = "…" if utf8 else "..."
    keep = max(width - len(ellipsis), 0)
    return f"{text[:keep].rstrip()}{ellipsis}"


def _cut_whole_words(text: str, room: int, *, utf8: bool) -> str:
    """Cut after the last whole word that leaves room, ending in an ellipsis."""
    if len(text) <= room:
        return text
    ellipsis = "…" if utf8 else "..."
    keep = max(room - len(ellipsis), 0)
    cut = ""
    for word in text.split(" "):
        candidate = word if not cut else f"{cut} {word}"
        if len(candidate) > keep:
            break
        cut = candidate
    if not cut:
        return f"{text[:keep]}{ellipsis}"
    return f"{cut}{ellipsis}"


def _wrap(text: str, room: int) -> list[str]:
    """Wrap at a space; a word longer than the room is broken at the edge."""
    room = max(room, 1)
    out: list[str] = []
    line = ""
    for word in text.split(" "):
        if line and len(line) + 1 + len(word) <= room:
            line = f"{line} {word}"
            continue
        if line:
            out.append(line)
            line = ""
        rest = word
        while len(rest) > room:
            out.append(rest[:room])
            rest = rest[room:]
        line = rest
    if line:
        out.append(line)
    return out or [""]


def _issue_width(rows: Sequence[LogRecord]) -> int:
    """The issue column: as wide as the widest issue in view, at least 3."""
    numbers = [record.issue for record in rows if record.issue is not None]
    return max(ISSUE_MIN_WIDTH, len(f"#{max(numbers, default=0)}"))


def _open_asks(records: Sequence[LogRecord]) -> list[LogRecord]:
    """The ``NEEDS YOU`` lines that still wait: asked and never answered."""
    answered = {
        record.payload.get("asked_event") for record in records if record.event_type == "operator.answered"
    }
    return [
        record
        for record in records
        if record.event_type == "operator.asked" and record.event_id not in answered
    ]


def _pause_open(records: Sequence[LogRecord]) -> bool:
    """Whether a ``LOOP PAUSED`` is open: paused and never resumed or stopped."""
    paused = False
    for record in records:
        if record.event_type == "loop.paused":
            paused = True
        elif record.event_type in {"loop.resumed", "loop.stopped"}:
            paused = False
    return paused


def _down_open(records: Sequence[LogRecord]) -> bool:
    """Whether the log is down: the newest source word is ``LOG DOWN``."""
    down = False
    for record in records:
        if record.event_type == "source.lost":
            down = True
        elif record.event_type == "source.back":
            down = False
    return down


def _stop_current(records: Sequence[LogRecord]) -> bool:
    """Whether the loop is stopped: the newest word is ``loop stopped``."""
    stopped = False
    for record in records:
        if record.event_type == "loop.started":
            stopped = False
        elif record.event_type == "loop.stopped":
            stopped = True
    return stopped


def _newest_outcome(records: Sequence[LogRecord]) -> str | None:
    """The outcome of the newest ``delivery.finished``, if any."""
    outcome = None
    for record in records:
        if record.event_type == "delivery.finished":
            named = record.payload.get("outcome")
            outcome = named if isinstance(named, str) else None
    return outcome


def _in_flight(records: Sequence[LogRecord], *, read_at: datetime) -> str | None:
    """The state of an attempt under way, or None when none is in flight.

    An attempt is under way from ``delivery.started`` until its pull
    request waits for checks or the attempt ends. While it is under way
    it is checking once its pull request opened, and quiet when it has
    shown no sign of life for ten minutes or an open ``QUIET`` stands.
    """
    under_way, checking, quiet = _course(records)
    if not under_way:
        return None
    if checking:
        return "checking"
    if quiet:
        return "quiet"
    last_sign = _last_sign(records, read_at.tzinfo)
    if last_sign is not None and read_at - last_sign >= timedelta(seconds=QUIET_S):
        return "quiet"
    return "running"


def _course(records: Sequence[LogRecord]) -> tuple[bool, bool, bool]:
    """Where the issue's course stands now: under way, checking, or quiet."""
    under_way = checking = quiet = False
    for record in records:
        event = record.event_type
        if event == "delivery.refused":
            under_way = False
        elif event == "delivery.started":
            under_way, checking = True, False
        elif event == "pr.opened":
            checking = True
        elif event in {"delivery.finished", "pr.merged"}:
            under_way, checking, quiet = False, False, False
        elif event == "delivery.quiet":
            quiet = True
        elif event not in NOT_A_SIGN_OF_LIFE:
            # A sign of life ends the quiet: the attempt speaks again.
            quiet = False
    return under_way, checking, quiet


def _last_sign(records: Sequence[LogRecord], tz: tzinfo | None) -> datetime | None:
    """The newest sign of life of the issue's events, in the page's zone."""
    last_sign: datetime | None = None
    for record in records:
        if record.event_type in NOT_A_SIGN_OF_LIFE:
            continue
        local = _local(record.occurred_at, tz)
        if local is not None:
            last_sign = local
    return last_sign


__all__ = [
    "MARKS",
    "NARROW_WIDTH",
    "STANDARD_WIDTH",
    "WORD_COLOURS",
    "alarm",
    "first_line",
    "issue_mark",
    "issue_state",
    "needs_you_count",
    "render",
]
