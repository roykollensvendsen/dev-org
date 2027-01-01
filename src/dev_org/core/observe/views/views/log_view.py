"""The printed log page: one event, one line, four columns, at any width.

The store holds records (:mod:`dev_org.core.observe.log.log`); this module turns them
into the page the operator reads (LOG-R10 to LOG-R23):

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
- The question decides the rows: one issue's events, a time window, and
  without ``--since`` the newest 200 events, counted before folding
  (LOG-R18). Neighbouring repeats fold into one line that shows time,
  never a count of looks (LOG-R17).
- The word column holds only the words of the catalogue or ``unknown
  event``; exactly seven words are in capitals. Times are local on screen
  and UTC in the record; a day line stands before the first event and
  again wherever the local date changes.
- No text is lost to the width: a title or a commit subject that does not
  fit is cut after its last whole word and ends in an ellipsis, and any
  other text wraps at a space. A ``next:`` line is never cut or wrapped,
  except under ``refused``, where it is a sentence and wraps (LOG-R28).
- What the engine used is shown as it reported it: the ``used:`` line of
  an attempt's end and of ``closed`` is the engine's report, summed from
  the exact numbers and never estimated (LOG-R23).

This module is core policy: it knows the record contract and the page's
rules, never a store, a terminal or an engine. The reading, the zone, the
width decision and the colour decision are the caller's, and every one of
them is an argument, so the page is proven without a terminal.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log import (
    LogRecord,
    usage_line,
    used_line,
    word_for,
)
from dev_org.core.observe.views.views.issue_state import (
    MARKS,
    alarm,
    issue_mark,
    issue_state,
    local_time,
    needs_you_count,
)

if TYPE_CHECKING:
    from datetime import date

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

#: The detail line that holds a command is never cut or wrapped (LOG-R15).
NEXT_LABEL = "next:"

#: The mark of a claimed field: the record names it in ``claimed`` and the
#: line ends in ``(claimed)``; the text itself never holds it (LOG-R21).
CLAIMED_MARK = "(claimed)"

#: The payload field that stands on its own detail line; every other
#: claimed field is named in the text (LOG-R23 gives ``used`` its line).
USED_FIELD = "used"

#: The events whose ``used`` payload reads as a ``used:`` detail line: an
#: attempt's end without a merge and ``closed`` (LOG-R23).
USED_LINE_EVENTS = frozenset({"delivery.finished", "issue.closed"})

#: The events a view shows without ``--since``: the newest of these,
#: counted before folding (LOG-R18).
VIEW_LIMIT = 200

#: The line that stands where older events were left out by the limit
#: (LOG-R12, LOG-R18).
OLDER_HIDDEN_LINE = "older events not shown: use --since"

_SUBJECT_SUFFIX = re.compile(r" \(\d+ files?(?:, by dev-org)?\)$")


@dataclasses.dataclass(frozen=True)
class LogView:
    """One page as the caller sets it: the question and the form (LOG-R10).

    The page's question is the issue and the time window; the form is the
    project, the moment of reading, the width, the colour and the marks.
    ``project`` and ``read_at`` are the two a caller must set; everything
    else has a default that reads the whole log as its newest events.
    """

    project: str
    read_at: datetime
    issue: int | None = None
    since: datetime | None = None
    until: datetime | None = None
    narrow: bool = False
    color: bool = False
    utf8: bool = True
    kept_pending: int = 0


@dataclasses.dataclass(frozen=True)
class EventForm:
    """One event line's fitted form: the columns, the room and the marks.

    A whole page builds one for all its events; a ``--follow`` view builds
    one at the page's width and lays every new event out in it.
    """

    read_at: datetime
    issue_width: int
    room: int
    indent: str
    narrow: bool = False
    color: bool = False
    utf8: bool = True


def selection(
    records: Sequence[LogRecord],
    *,
    issue: int | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> tuple[list[LogRecord], bool]:
    """The events that match the question, oldest first, within the limit.

    The question is the issue and the time window: ``since`` includes its
    moment and ``until`` leaves it out, so equal moments give an empty
    view (LOG-R20). Without ``since`` the newest :data:`VIEW_LIMIT` events
    are shown, counted before folding; ``since`` lifts the limit (LOG-R18).
    The second item says whether the limit left older events out.
    """
    rows = [
        record
        for record in records
        if (issue is None or record.issue == issue) and _in_window(record, since=since, until=until)
    ]
    if since is None and len(rows) > VIEW_LIMIT:
        return rows[-VIEW_LIMIT:], True
    return rows, False


def _in_window(record: LogRecord, *, since: datetime | None, until: datetime | None) -> bool:
    """Whether one record falls in the window; a record with no readable time stays in."""
    if since is None and until is None:
        return True
    try:
        moment = datetime.fromisoformat(record.occurred_at)
    except ValueError:
        return True
    if moment.tzinfo is None:
        return True
    if since is not None and moment < since:
        return False
    return not (until is not None and moment >= until)


def render(records: Sequence[LogRecord], view: LogView) -> list[str]:
    """The page for one question: the whole log, or one issue's events.

    Returns the lines for stdout, in order: the two opening lines, the
    line that names older events left out when the limit hid them, then
    the day lines and one event per line, oldest first, with neighbouring
    repeats folded (LOG-R17). :data:`LogView.read_at` is the moment of
    reading in the zone the page names and every event time is shown in
    that zone; the view's ``narrow`` gives the 40-column form, and its
    ``kept_pending`` the number of events kept on the hub that are not in
    the log yet (LOG-R8).
    """
    rows, hidden = selection(records, issue=view.issue, since=view.since, until=view.until)
    form_width = NARROW_WIDTH if view.narrow else STANDARD_WIDTH
    lines = _opening_lines(records, rows, view)
    if hidden:
        lines.append(OLDER_HIDDEN_LINE)
    if not rows:
        lines.append(
            _nothing(records, issue=view.issue, since=view.since, until=view.until, read_at=view.read_at)
        )
        return [line.rstrip() for line in lines]
    columns = issue_width(rows)
    text_column = TIME_WIDTH + len(GAP) + columns + len(GAP) + WORD_WIDTH + len(GAP)
    room = max(form_width - text_column, 1)
    indent = " " * text_column
    form = EventForm(
        read_at=view.read_at,
        issue_width=columns,
        room=room,
        indent=indent,
        narrow=view.narrow,
        color=view.color,
        utf8=view.utf8,
    )
    day: date | None = None
    for record in fold(rows, view.read_at):
        local = local_time(record.occurred_at, view.read_at.tzinfo)
        if local is not None and (day is None or local.date() != day):
            lines.append(day_line(local))
            day = local.date()
        lines.extend(event_lines(record, form))
    return [line.rstrip() for line in lines]


def day_line(moment: datetime) -> str:
    """The day line: before the first event and at every change of day (LOG-R13)."""
    return f"-- {moment:%A} {moment.day} {moment:%B} {moment.year} --"


def live_line(records: Sequence[LogRecord], *, now: datetime) -> str:
    """The live line of a ``--follow`` view (LOG-R19).

    The clock, the alarm of ``dev-org status`` when one holds, and the
    count of what needs the operator. It is rewritten in place and never
    scrolls.
    """
    return f"now {now:%H:%M:%S}, {live_words(records)}"


def live_words(records: Sequence[LogRecord]) -> str:
    """The live line after its clock: the alarm when one holds, and the count.

    It depends on the records alone, so a follow that read nothing new can
    keep it and only move the clock (issue #6400).
    """
    count = needs_you_count(records)
    counted = "1 needs you" if count == 1 else f"{count} need you"
    held = alarm(records)
    if held is not None:
        return f"{held[:-1]}, {counted}"
    return counted


def fold_key(record: LogRecord) -> str | None:
    """The key that makes neighbouring records fold into one line (LOG-R17).

    ``edited`` lines of one attempt fold together, ``idle`` lines with
    the same words, and ``no_place`` waits of one issue for one resource
    (issue #6634); every other event never folds. None means the record
    stands on its own line.
    """
    if record.event_type == "work.edited":
        return f"edited:{record.issue}:{record.attempt}"
    if record.event_type == "loop.idle":
        return f"idle:{record.text}"
    if record.event_type == "loop.no_place":
        return f"no_place:{record.issue}:{record.payload.get('resource')}:{record.text}"
    return None


def fold(records: Sequence[LogRecord], read_at: datetime) -> list[LogRecord]:
    """The records with each run of foldable neighbours replaced by its fold.

    A fold shows time, never a count of looks (LOG-R17). Neighbouring
    ``edited`` lines of one attempt become ``<n> edits in <k> files, last
    at HH:MM:SS`` at the time of the first; neighbouring ``idle`` lines
    with the same words end in ``; again at HH:MM:SS``; neighbouring
    ``no_place`` waits end in the span they lasted, ``; for 12 min``. Any other line
    between them ends the fold, and ``--json`` never folds.
    """
    out: list[LogRecord] = []
    group: list[LogRecord] = []
    key: str | None = None
    for record in records:
        record_key = fold_key(record)
        if record_key is not None and record_key == key:
            group.append(record)
            continue
        if group:
            out.append(_folded(group, read_at))
            group = []
        if record_key is None:
            key = None
            out.append(record)
        else:
            group = [record]
            key = record_key
    if group:
        out.append(_folded(group, read_at))
    return out


def _folded(group: Sequence[LogRecord], read_at: datetime) -> LogRecord:
    """One fold as the record that carries its line: the first, with the fold's text."""
    first = group[0]
    if len(group) == 1:
        return first
    last = local_time(group[-1].occurred_at, read_at.tzinfo)
    when = f"{last:%H:%M:%S}" if last is not None else "--:--:--"
    if first.event_type == "work.edited":
        files: set[str] = set()
        for record in group:
            listed = record.payload.get("files")
            if isinstance(listed, Sequence) and not isinstance(listed, str):
                files.update(item for item in listed if isinstance(item, str))
        text = f"{_counted(len(group), 'edit')} in {_counted(len(files), 'file')}, last at {when}"
        return dataclasses.replace(first, text=text)
    if first.event_type == "loop.no_place":
        return dataclasses.replace(first, text=f"{first.text}; for {_span(group, read_at)}")
    return dataclasses.replace(first, text=f"{first.text}; again at {when}")


def _span(group: Sequence[LogRecord], read_at: datetime) -> str:
    """How long a run of waits lasted, first to last: ``40 s``, ``12 min`` or ``2 h 5 min``."""
    start = local_time(group[0].occurred_at, read_at.tzinfo)
    end = local_time(group[-1].occurred_at, read_at.tzinfo)
    seconds = int((end - start).total_seconds()) if start is not None and end is not None else 0
    if seconds < _MINUTE:
        return f"{seconds} s"
    hours, minutes = divmod(seconds // _MINUTE, _MINUTE)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


#: Seconds in a minute, and minutes in an hour.
_MINUTE = 60


def _counted(number: int, noun: str) -> str:
    """A counted word that follows its number: ``1 file``, ``3 files``."""
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def _nothing(
    records: Sequence[LogRecord],
    *,
    issue: int | None,
    since: datetime | None,
    until: datetime | None,
    read_at: datetime,
) -> str:
    """The one line that says the question holds nothing (LOG-R8).

    A log that was read and holds nothing for the question is never empty
    silence: it names the question's newest event, with its day when that
    is not the day of reading.
    """
    if issue is not None:
        mine = [record for record in records if record.issue == issue]
        if mine and since is not None:
            return f"no events for #{issue} since {_moment(since, read_at)}{_newest_tail(mine, read_at)}"
        return f"no events for #{issue} yet"
    if not records:
        return "no events yet"
    if since is not None:
        return f"no events since {_moment(since, read_at)}{_newest_tail(records, read_at)}"
    if until is not None:
        return f"no events before {_moment(until, read_at)}{_newest_tail(records, read_at)}"
    return "no events yet"


def _moment(moment: datetime, read_at: datetime) -> str:
    """A window moment as the page shows it: HH:MM:SS in the page's zone."""
    return f"{moment.astimezone(read_at.tzinfo):%H:%M:%S}" if read_at.tzinfo else f"{moment:%H:%M:%S}"


def _newest_tail(records: Sequence[LogRecord], read_at: datetime) -> str:
    """``; the newest is from HH:MM:SS``, with the day when that is not today."""
    newest: datetime | None = None
    for record in records:
        local = local_time(record.occurred_at, read_at.tzinfo)
        if local is not None and (newest is None or local > newest):
            newest = local
    if newest is None:
        return ""
    if read_at.tzinfo is not None and newest.date() != read_at.date():
        return f"; the newest is from {newest:%Y-%m-%d} {newest:%H:%M:%S}"
    return f"; the newest is from {newest:%H:%M:%S}"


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


def _opening_lines(
    records: Sequence[LogRecord],
    rows: Sequence[LogRecord],
    view: LogView,
) -> list[str]:
    """The two opening lines: line 1 names the question, line 2 the reading."""
    if view.issue is None:
        line1 = first_line(records)
    else:
        line1 = f"{issue_mark(rows, read_at=view.read_at, utf8=view.utf8)} #{view.issue} {_title(rows)}"
    zone = view.read_at.tzname() or "UTC"
    line2 = f"{view.project}, read {view.read_at:%H:%M} {zone}"
    if view.kept_pending:
        line2 = f"{line2}; {_counted(view.kept_pending, 'event')} not yet in the log"
    form_width = NARROW_WIDTH if view.narrow else STANDARD_WIDTH
    return [_cut_title(line1, form_width, utf8=view.utf8), _cut_title(line2, form_width, utf8=view.utf8)]


def _title(rows: Sequence[LogRecord]) -> str:
    """The issue's title: the newest ``picked`` line that names it."""
    title = ""
    for record in rows:
        if record.event_type == "delivery.picked":
            named = record.payload.get("title")
            if isinstance(named, str):
                title = named
    return title


def event_lines(record: LogRecord, form: EventForm) -> list[str]:
    """One event's lines: the event line and its detail lines, fitted.

    A ``--follow`` view appends one event at a time with the same fitting
    the whole page uses, so this is public.
    """
    word = word_for(record.event_type, record.payload)
    prefix = _prefix(record, read_at=form.read_at, issue_width=form.issue_width, word=word, color=form.color)
    text = _claimed_text(record)
    details = _details(record)
    if form.narrow:
        # The first line holds time, issue and word; the text and every
        # detail line follow below it, two columns in (LOG-R11).
        lines = [prefix]
        room_narrow = NARROW_WIDTH - len(NARROW_INDENT)
        if text:
            parts = _fit(text, room_narrow, record=record, utf8=form.utf8)
            lines.extend(f"{NARROW_INDENT}{part}" for part in parts)
        for detail in details:
            lines.extend(_detail_lines(detail, room_narrow, indent=NARROW_INDENT))
        lines.extend(_refusal_lines(record, room_narrow, indent=NARROW_INDENT))
        return lines
    # A word wider than its column pushes the text right; the room gives
    # way by as much, so the line still ends within 80 (LOG-R10).
    room = max(form.room - max(len(word) - WORD_WIDTH, 0), 1)
    parts = _fit(text, room, record=record, utf8=form.utf8)
    lines = [f"{prefix}{GAP}{parts[0]}"]
    lines.extend(f"{form.indent}{part}" for part in parts[1:])
    for detail in details:
        lines.extend(_detail_lines(detail, room, indent=form.indent))
    lines.extend(_refusal_lines(record, room, indent=form.indent))
    return lines


def _prefix(record: LogRecord, *, read_at: datetime, issue_width: int, word: str, color: bool) -> str:
    """The event line's first three columns: time, issue and word."""
    local = local_time(record.occurred_at, read_at.tzinfo)
    when = f"{local:%H:%M:%S}" if local is not None else "--:--:--"
    issue = f"#{record.issue}" if record.issue is not None else ""
    coloured = f"\033[{WORD_COLOURS[word]}m{word}\033[0m" if color and word in WORD_COLOURS else word
    pad = " " * max(WORD_WIDTH - len(word), 0)
    return f"{when:<{TIME_WIDTH}}{GAP}{issue.ljust(issue_width)}{GAP}{coloured}{pad}"


def _details(record: LogRecord) -> list[str]:
    """The record's detail lines, with ``used`` carrying its claim.

    An attempt's end without a merge and ``closed`` carry their ``used:``
    line as the engine reported it: the line is the record's own ``used``
    report, formatted and never estimated (LOG-R23). It stands before
    ``kept:``, ``left alone:``, ``then:`` and ``next:`` (LOG-R15).
    """
    printer = _DETAIL_PRINTERS.get(record.event_type, _plain_details)
    return printer(record)


def _claims_used(record: LogRecord) -> bool:
    """Whether the record claims its ``used`` report and the engine reported one."""
    return USED_FIELD in record.claimed and _used_reported(record.payload)


def _used_details(record: LogRecord) -> list[str]:
    """An attempt's end or ``closed``: the ``used:`` line rebuilt from the report."""
    used = record.payload.get(USED_FIELD)
    if not isinstance(used, Mapping):
        return _plain_details(record)
    base = [detail for detail in record.details if not detail.startswith(f"{USED_FIELD}:")]
    base.insert(_before_closing_details(base), _used_detail_line(record, used))
    return base


def _used_detail_line(record: LogRecord, used: Mapping[str, object]) -> str:
    """The ``used:`` line as the engine reported it, marked when claimed."""
    line = f"{USED_FIELD}: {used_line([used])}"
    if _claims_used(record) and CLAIMED_MARK not in line:
        line = f"{line} {CLAIMED_MARK}"
    return line


def _before_closing_details(base: Sequence[str]) -> int:
    """Where the ``used:`` line goes: before ``kept:``, ``left alone:``, ``then:`` and ``next:``."""
    closing = ("kept:", "left alone:", "then:", "next:")
    for index, detail in enumerate(base):
        if detail.startswith(closing):
            return index
    return len(base)


def _usage_details(record: LogRecord) -> list[str]:
    """A session's usage: the ``usage:`` line last, always marked claimed."""
    line = f"usage: {usage_line(record.payload)}"
    if CLAIMED_MARK not in line:
        line = f"{line} {CLAIMED_MARK}"
    base = [detail for detail in record.details if not detail.startswith("usage:")]
    base.append(line)
    return base


def _plain_details(record: LogRecord) -> list[str]:
    """Any other record: its details as written, a claimed ``used:`` line marked."""
    if not _claims_used(record):
        return list(record.details)
    return [_mark_claimed_used(detail) for detail in record.details]


def _mark_claimed_used(detail: str) -> str:
    """A ``used:`` detail line with the claimed mark added once."""
    if detail.startswith(f"{USED_FIELD}:") and CLAIMED_MARK not in detail:
        return f"{detail} {CLAIMED_MARK}"
    return detail


#: The detail printer for each kind of record; any other kind prints plainly.
_DETAIL_PRINTERS: dict[str, Callable[[LogRecord], list[str]]] = {
    **dict.fromkeys(USED_LINE_EVENTS, _used_details),
    "session.usage": _usage_details,
}


def _detail_lines(detail: str, room: int, *, indent: str) -> list[str]:
    """One detail line at its room; a ``next:`` line is never cut or wrapped."""
    if detail.startswith(NEXT_LABEL):
        return [f"{indent}{detail}"]
    return [f"{indent}{part}" for part in _wrap(detail, room)]


def _refusal_lines(record: LogRecord, room: int, *, indent: str) -> list[str]:
    """The cause and the fix of a refused delivery, as ``deliver`` prints them (LOG-R28).

    Both come from the record's ``detail``, so an older record without them
    prints nothing here. The fix is a sentence more often than a command, so
    it wraps like the cause instead of running past the form's width.
    """
    detail = record.payload.get("detail")
    if record.event_type != "delivery.refused" or not isinstance(detail, Mapping):
        return []
    lines: list[str] = []
    for label in ("why", "next"):
        words = detail.get(label)
        if isinstance(words, str) and words:
            lines.extend(f"{indent}{part}" for part in _wrap(f"{label}: {' '.join(words.split())}", room))
    return lines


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


def issue_width(rows: Sequence[LogRecord]) -> int:
    """The issue column: as wide as the widest issue in view, at least 3."""
    numbers = [record.issue for record in rows if record.issue is not None]
    return max(ISSUE_MIN_WIDTH, len(f"#{max(numbers, default=0)}"))


__all__ = [
    "MARKS",
    "NARROW_WIDTH",
    "STANDARD_WIDTH",
    "VIEW_LIMIT",
    "WORD_COLOURS",
    "EventForm",
    "LogView",
    "alarm",
    "day_line",
    "event_lines",
    "first_line",
    "fold",
    "fold_key",
    "issue_mark",
    "issue_state",
    "issue_width",
    "live_line",
    "local_time",
    "needs_you_count",
    "render",
    "selection",
]
