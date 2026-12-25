"""The delivery window: one issue's own log, drawn in place (TMUX-R10 to R19).

A delivery window shows its own delivery only: eight header rows, its log
rows, and a needs block ending on the pane's last row. The rows and their
order are the same at every width; only the cut moves. Rows that do not fit
give way in a fixed order — the oldest log rows first (then one
``earlier: dev-org log <issue>`` line), then header rows 7, 6, 5, 4, 3, 8 —
and rows 1, 2 and the needs bar never give way (TMUX-R14).

This module is core policy: it turns log records into the exact rows a pane
draws, and knows nothing about tmux, a store or a terminal. The caller owns
the reading of the log, the pane's size, the redraw clock and the tmux
commands. Other modules import these names through
:mod:`dev_org.core.views.windows`, which the ``views@1`` contract names.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.log import word_for
from dev_org.core.views.issue_state import MARKS, NOT_A_SIGN_OF_LIFE
from dev_org.core.views.log_view import STANDARD_WIDTH, WORD_WIDTH, fold
from dev_org.core.views.needs import (
    _at,
    _attempt_row,
    _engine_row,
    _Needs,
    _needs_for,
    _next_row,
    _title_of,
)
from dev_org.core.views.needs_facts import _Facts, _facts, _issue_records
from dev_org.core.views.text import CLAIMED_MARK, clean_text
from dev_org.core.views.text import moment_short as _moment_short
from dev_org.core.views.text import record_text as _clean_text

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.core.log import LogRecord

#: The truth bar reads ``stale`` when the last good read of the log is older
#: than this (TMUX-R12).
LOG_STALE_AFTER_S = 15


#: The header rows that can give way, in the order they go (TMUX-R14).
GIVE_WAY_ORDER = (7, 6, 5, 4, 3, 8)

#: The events dev-org checked itself: the newest of these, in the current
#: attempt, is the ``checked`` row (TMUX-R16).
CHECKED_EVENTS = frozenset(
    {
        "work.committed",
        "checks.local",
        "branch.pushed",
        "pr.opened",
        "pr.checks",
        "pr.merged",
        "issue.closed",
    }
)

#: The events the engine reported: the newest of these, at or before the
#: newest sign of life, is the ``seen`` row's word and text (TMUX-R16).
SEEN_EVENTS = frozenset({"work.edited", "session.ended"})

#: In the narrow form rows 5 and 6 leave these words out, because their
#: text already says what happened (TMUX-R16).
NARROW_DROPPED_WORDS = frozenset({"committed", "engine done", "closed"})

#: The label column of rows 5 to 7, padded to this width (TMUX-E6).
LABEL_WIDTH = 8


def display_width(text: str) -> int:
    """The columns text takes: a mark and ``…`` one, a wide character two."""
    width = 0
    for char in text:
        if unicodedata.combining(char):
            continue
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return width


def _take(text: str, room: int) -> str:
    """The longest start of text that fits in room columns."""
    kept: list[str] = []
    used = 0
    for char in text:
        width = display_width(char)
        if used + width > room:
            break
        kept.append(char)
        used += width
    return "".join(kept)


def _ellipsis(*, utf8: bool) -> str:
    """The cut mark: ``…``, or ``...`` where the locale is not UTF-8."""
    return "…" if utf8 else "..."


def _cut_right(text: str, room: int, *, utf8: bool, suffix: str = "") -> str:
    """Cut at the right to fit room columns, ending in the cut mark.

    The suffix (`` (claimed)``) is never cut: the text before it is.
    """
    if room <= 0:
        return suffix.strip()[:room] if room == 0 else ""
    if display_width(text + suffix) <= room:
        return text + suffix
    budget = room - display_width(suffix)
    mark = _ellipsis(utf8=utf8)
    keep = max(budget - display_width(mark), 0)
    return _take(text, keep).rstrip() + mark + suffix


def _cut_path(text: str, room: int, *, utf8: bool, suffix: str = "") -> str:
    """A path cut at the left, at a ``/``, so the file name stays (TMUX-R10)."""
    if display_width(text + suffix) <= room:
        return text + suffix
    budget = room - display_width(suffix)
    mark = _ellipsis(utf8=utf8)
    room_for_path = budget - display_width(mark)
    for index, char in enumerate(text):
        if char == "/" and display_width(text[index:]) <= room_for_path:
            return mark + text[index:] + suffix
    return _cut_right(text, room, utf8=utf8, suffix=suffix)


def _fit_text(text: str, room: int, *, utf8: bool, claimed: bool = False, is_path: bool = False) -> str:
    """One text fitted to its room: path, claimed mark and cut in their places."""
    body = text
    suffix = ""
    if claimed:
        suffix = f" {CLAIMED_MARK}"
        if body.endswith(CLAIMED_MARK):
            body = body[: -len(CLAIMED_MARK)].rstrip()
    if is_path and "/" in body and " " not in body:
        return _cut_path(body, room, utf8=utf8, suffix=suffix)
    return _cut_right(body, room, utf8=utf8, suffix=suffix)


def _inline_claimed(record: LogRecord) -> bool:
    """Whether the record's line ends in ``(claimed)``: an inline claimed field."""
    return any(name != "used" for name in record.claimed)


def _until_engine_done(issue_records: Sequence[LogRecord], current: int | None) -> Sequence[LogRecord]:
    """The records up to the current attempt's newest ``engine done``; all of them without one."""
    for index in range(len(issue_records) - 1, -1, -1):
        record = issue_records[index]
        if record.event_type == "session.ended" and record.attempt == current:
            return issue_records[: index + 1]
    return issue_records


def _is_sign_of_life(record: LogRecord, current: int | None) -> bool:
    """Whether the record is a sign of life of the current attempt, or of any when none is known."""
    return (current is None or record.attempt == current) and record.event_type not in NOT_A_SIGN_OF_LIFE


def _last_sign_time(
    issue_records: Sequence[LogRecord], current: int | None, read_at: datetime
) -> datetime | None:
    """The newest sign of life in the current attempt (the vocabulary).

    The engine's own signs end with its turn: events after ``engine done``
    are dev-org checking, and move ``checked``, never ``seen`` (TMUX-E18).
    """
    moments = [
        moment
        for record in _until_engine_done(issue_records, current)
        if _is_sign_of_life(record, current) and (moment := _at(record, read_at)) is not None
    ]
    return max(moments, default=None)


def _newest_seen(
    issue_records: Sequence[LogRecord], current: int | None, read_at: datetime, sign_at: datetime
) -> LogRecord | None:
    """The engine's newest own event of the attempt, at or before its newest sign of life."""
    for record in reversed(issue_records):
        if record.event_type in SEEN_EVENTS and record.attempt == current:
            moment = _at(record, read_at)
            if moment is not None and moment <= sign_at:
                return record
    return None


def _event_value(record: LogRecord, when: str, *, narrow: bool) -> str:
    """``<time> <word> <text>`` of one event; the narrow form leaves some words out."""
    word = clean_text(record.word or word_for(record.event_type, record.payload))
    text = _clean_text(record.text)
    if narrow and word in NARROW_DROPPED_WORDS:
        return f"{when} {text}".strip()
    return f"{when} {word} {text}".strip()


def _seen_row_value(
    issue_records: Sequence[LogRecord], facts: _Facts, read_at: datetime, *, narrow: bool
) -> tuple[str, bool]:
    """Row 5's value and whether its text is a path: seen, from its own events."""
    sign_at = _last_sign_time(issue_records, facts.current_attempt, read_at)
    if sign_at is None:
        return "nothing yet", False
    record = _newest_seen(issue_records, facts.current_attempt, read_at, sign_at)
    if record is None:
        return "nothing yet", False
    value = _event_value(record, _moment_short(sign_at, read_at), narrow=narrow)
    return value, record.event_type == "work.edited"


def _checked_row_value(
    issue_records: Sequence[LogRecord], facts: _Facts, read_at: datetime, *, narrow: bool
) -> tuple[str, bool]:
    """Row 6's value and whether its text is a path: checked, never copied from seen."""
    candidates = [
        record
        for record in issue_records
        if record.event_type in CHECKED_EVENTS and record.attempt == facts.current_attempt
    ]
    if not candidates:
        return "nothing yet", False
    record = candidates[-1]
    moment = _at(record, read_at)
    when = _moment_short(moment, read_at) if moment is not None else "--:--"
    return _event_value(record, when, narrow=narrow), False


def _state_change_time(
    issue_records: Sequence[LogRecord], facts: _Facts, read_at: datetime
) -> datetime | None:
    """When the delivery entered the state row 1 names (TMUX-R15)."""
    if facts.state == "quiet":
        sign_at = _last_sign_time(issue_records, facts.current_attempt, read_at)
        if sign_at is not None:
            return sign_at
    pick = _STATE_CHANGE_RECORD.get(facts.state)
    chosen = pick(issue_records, facts) if pick is not None else None
    if chosen is None and issue_records:
        chosen = issue_records[-1]
    return _at(chosen, read_at) if chosen is not None else None


def _last_of(issue_records: Sequence[LogRecord], event_types: frozenset[str]) -> LogRecord | None:
    """The newest record of one of ``event_types``, or None."""
    found = [record for record in issue_records if record.event_type in event_types]
    return found[-1] if found else None


def _ended_record(issue_records: Sequence[LogRecord], _facts: _Facts) -> LogRecord | None:
    """A done delivery changed state at its newest merge or close."""
    return _last_of(issue_records, frozenset({"pr.merged", "issue.closed"}))


def _checking_record(issue_records: Sequence[LogRecord], facts: _Facts) -> LogRecord | None:
    """A checking delivery changed state at its newest pull request, else its start."""
    opened = _last_of(issue_records, frozenset({"pr.opened"}))
    return opened if opened is not None else facts.started


def _started_record(_issue_records: Sequence[LogRecord], facts: _Facts) -> LogRecord | None:
    """A running delivery changed state when its attempt started."""
    return facts.started


def _asked_record(_issue_records: Sequence[LogRecord], facts: _Facts) -> LogRecord | None:
    """A delivery that needs you changed state at its open question, else its finish."""
    return facts.open_ask or facts.finished


def _finished_record(_issue_records: Sequence[LogRecord], facts: _Facts) -> LogRecord | None:
    """A failed or waiting delivery changed state when its attempt finished."""
    return facts.finished


#: The record each state of row 1 counts its ``since`` from (TMUX-R15). A
#: state not named here, or a pick that finds nothing, falls back to the
#: newest record.
_STATE_CHANGE_RECORD = {
    "done": _ended_record,
    "checking": _checking_record,
    "running": _started_record,
    "needs you": _asked_record,
    "partial": _asked_record,
    "failed": _finished_record,
    "waiting": _finished_record,
}


def _bar(prefix: str, width: int, *, utf8: bool) -> str:
    """A bar filled with ``-`` to the width (TMUX-R12, TMUX-R18)."""
    if display_width(prefix) >= width:
        return _cut_right(prefix, width, utf8=utf8)
    return prefix + " " + "-" * (width - display_width(prefix) - 1)


def _wrap_sentences(text: str, width: int) -> list[str]:
    """Sentences wrapped at spaces: the one text on a pane that may wrap."""
    lines: list[str] = []
    current = ""
    for word in text.split():
        if current and display_width(f"{current} {word}") <= width:
            current = f"{current} {word}"
            continue
        if current:
            lines.append(current)
            current = ""
        rest = word
        while display_width(rest) > width:
            piece = _take(rest, width)
            lines.append(piece)
            rest = rest[len(piece) :]
        current = rest
    if current:
        lines.append(current)
    return lines


@dataclass
class _NeedsParts:
    """A needs block in three parts, so its sentences can give way (TMUX-R14)."""

    bar_line: str
    sentence_lines: list[str]
    tail_lines: list[str]


def _needs_parts(needs: _Needs, issue: int, *, width: int, utf8: bool) -> _NeedsParts:
    """The needs block drawn: bar, wrapped sentences, blank, labels and commands."""
    sentence_lines = _wrap_sentences(needs.sentences, width) if needs.sentences else []
    tail: list[str] = []
    for label, command in needs.commands:
        if label is not None:
            tail.append(_cut_right(clean_text(label), width, utf8=utf8))
        drawn = command if display_width(f"  {command}") <= width else f"dev-org show {issue}"
        tail.append(f"  {clean_text(drawn)}")
    if sentence_lines and tail:
        tail = ["", *tail]
    return _NeedsParts(
        bar_line=_bar(clean_text(needs.bar), width, utf8=utf8), sentence_lines=sentence_lines, tail_lines=tail
    )


def _log_groups(
    issue_records: Sequence[LogRecord], read_at: datetime, *, width: int, utf8: bool
) -> list[list[str]]:
    """One issue's log rows: an event a group, detail lines left out (TMUX-R16)."""
    narrow = width < STANDARD_WIDTH
    groups: list[list[str]] = []
    for folded in fold(list(issue_records), read_at):
        text = _clean_text(folded.text)
        claimed = _inline_claimed(folded)
        is_path = folded.event_type == "work.edited"
        moment = _at(folded, read_at)
        when = f"{moment:%H:%M:%S}" if moment is not None else "--:--:--"
        word = clean_text(folded.word or word_for(folded.event_type, folded.payload))
        if narrow:
            lines = [f"{when} {word}".rstrip()]
            if text:
                lines.append(f"  {_fit_text(text, width - 2, utf8=utf8, claimed=claimed, is_path=is_path)}")
            groups.append(lines)
        else:
            prefix = f"{when} {word:<{WORD_WIDTH}} "
            room = max(width - display_width(prefix), 1)
            fitted = _fit_text(text, room, utf8=utf8, claimed=claimed, is_path=is_path) if text else ""
            groups.append([f"{prefix}{fitted}".rstrip()])
    return groups


@dataclass(frozen=True)
class _HeaderInput:
    """What the delivery window's header rows draw from, before fitting.

    ``facts`` and ``issue_records`` are derived once from the whole log by
    :func:`render_delivery_window`; ``issue``, ``width``, ``read_at``,
    ``utf8`` and ``broken_since`` are the caller-owned inputs the rows rest
    on, gathered so a header row can be drawn without lining up a long
    argument list (issue #4127).
    """

    facts: _Facts
    issue_records: Sequence[LogRecord]
    issue: int
    width: int
    read_at: datetime
    utf8: bool
    broken_since: datetime | None


def _row_one(header: _HeaderInput) -> str:
    """Row 1: mark, ``#<issue>`` and state word, with since at the last column."""
    facts = header.facts
    if header.broken_since is not None:
        left = f"#{header.issue} view broken"
        right = f"since {_moment_short(header.broken_since, header.read_at)}"
    else:
        mark = MARKS.get(facts.state, MARKS["ready"])[0 if header.utf8 else 1]
        left = f"{mark} #{header.issue} {facts.state}"
        change = _state_change_time(header.issue_records, facts, header.read_at)
        right = f"since {_moment_short(change, header.read_at)}" if change is not None else ""
    if not right:
        return _cut_right(left, header.width, utf8=header.utf8)
    if display_width(left) + 1 + display_width(right) <= header.width:
        gap = header.width - display_width(left) - display_width(right)
        return left + " " * gap + right
    room_left = max(header.width - display_width(right) - 1, 1)
    return _cut_right(left, room_left, utf8=header.utf8) + " " + right


def _seen_checked_rows(header: _HeaderInput) -> tuple[str, str]:
    """Rows 5 and 6: seen and checked, from different events, never copied."""
    narrow = header.width < STANDARD_WIDTH
    if header.broken_since is not None:
        unknown = f"unknown since {_moment_short(header.broken_since, header.read_at)}"
        return (
            _cut_right(f"{'seen':<{LABEL_WIDTH}}{unknown}", header.width, utf8=header.utf8),
            _cut_right(f"{'checked':<{LABEL_WIDTH}}{unknown}", header.width, utf8=header.utf8),
        )
    seen_value, seen_is_path = _seen_row_value(
        header.issue_records, header.facts, header.read_at, narrow=narrow
    )
    checked_value, checked_is_path = _checked_row_value(
        header.issue_records, header.facts, header.read_at, narrow=narrow
    )
    return (
        _labelled_seen_checked(
            "seen", seen_value, width=header.width, utf8=header.utf8, is_path=seen_is_path
        ),
        _labelled_seen_checked(
            "checked", checked_value, width=header.width, utf8=header.utf8, is_path=checked_is_path
        ),
    )


def _labelled_seen_checked(label: str, value: str, *, width: int, utf8: bool, is_path: bool) -> str:
    """One seen/checked row: the label padded, the text fitted at its place.

    The value is ``<time> <word> <text>`` (the word may be left out in the
    narrow form). A path text is cut at the left at its own place, so the
    file name stays; any other text is cut at the right.
    """
    head = f"{label:<{LABEL_WIDTH}}"
    when, space, remainder = value.partition(" ")
    word, space2, text = remainder.partition(" ")
    if is_path and space and space2:
        prefix = f"{head}{when} {word} "
        room = max(width - display_width(prefix), 1)
        return prefix + _fit_text(text, room, utf8=utf8, is_path=True)
    if value == "nothing yet":
        return _cut_right(f"{head}{value}", width, utf8=utf8)
    room = max(width - display_width(head), 1)
    return f"{head}{_fit_text(value, room, utf8=utf8, is_path=False)}"


@dataclass(frozen=True)
class _LogReading:
    """How the view's last read of the log went, for the truth bar (TMUX-R12).

    ``broken_since`` is set only when the read failed: the rows that rest on
    the log then say ``unknown since`` (TMUX-E16).
    """

    state: str
    moment: datetime
    broken_since: datetime | None = None


def _failed_reading(
    read_at: datetime, last_good_read_at: datetime | None, failed_since: datetime | None
) -> _LogReading:
    """A log that could not be read: the last good moment, and since when it is broken."""
    return _LogReading(
        state="unreachable",
        moment=last_good_read_at or failed_since or read_at,
        broken_since=failed_since or last_good_read_at or read_at,
    )


def _good_reading(read_at: datetime, last_good_read_at: datetime | None) -> _LogReading:
    """A log that was read: ``stale`` once its last good read is too old, else ``ok``."""
    moment = last_good_read_at or read_at
    stale = read_at - moment > timedelta(seconds=LOG_STALE_AFTER_S)
    return _LogReading(state="stale" if stale else "ok", moment=moment)


def _truth_prefix(reading: _LogReading) -> str:
    """The truth bar's words: the log's state, and when it was last read, with the zone."""
    zone = reading.moment.tzname() or ""
    return f"-- log {reading.state}, read {reading.moment:%H:%M:%S} {zone}".rstrip()


@dataclass(frozen=True)
class DeliveryInput:
    """What a caller tells the delivery window to draw, in one object.

    ``records`` is the whole log as last read; the window shows this issue's
    own records only, besides the loop's pause and stop. ``issue`` names the
    delivery. ``width`` and ``height`` are the pane in columns and rows.
    ``read_at`` is the moment of drawing in the zone the window names.
    ``last_good_read_at`` is the view's last good read of the log;
    ``read_failed`` and ``failed_since`` say the read failed and since when,
    for a broken view (TMUX-E16); ``log_error`` is the failure's message.
    ``utf8`` says whether the locale can draw the wide glyphs.
    """

    records: Sequence[LogRecord]
    issue: int
    width: int
    height: int
    read_at: datetime
    last_good_read_at: datetime | None = None
    read_failed: bool = False
    failed_since: datetime | None = None
    log_error: str | None = None
    utf8: bool = True


def render_delivery_window(window_input: DeliveryInput) -> list[str]:
    """The delivery window of one issue: exactly ``height`` rows, none wrapping.

    ``window_input`` holds the whole log as last read and the caller's size,
    clock and failure inputs, gathered so the window can be drawn without
    lining up a long argument list. The result is drawn again in place at the
    next drawing; nothing here scrolls.
    """
    width = max(window_input.width, 1)
    height = max(window_input.height, 1)
    issue_records = _issue_records(window_input.records, window_input.issue)
    facts = _facts(window_input.records, issue_records, read_at=window_input.read_at)

    if window_input.read_failed:
        reading = _failed_reading(
            window_input.read_at, window_input.last_good_read_at, window_input.failed_since
        )
    else:
        reading = _good_reading(window_input.read_at, window_input.last_good_read_at)
    broken_since = reading.broken_since
    header = _HeaderInput(
        facts=facts,
        issue_records=issue_records,
        issue=window_input.issue,
        width=width,
        read_at=window_input.read_at,
        utf8=window_input.utf8,
        broken_since=broken_since,
    )
    seen_row, checked_row = _seen_checked_rows(header)
    if broken_since is not None:
        next_value = f"unknown since {_moment_short(broken_since, window_input.read_at)}"
    else:
        next_value = _next_row(window_input.records, issue_records, facts, window_input.issue)
    rows: dict[int, str] = {
        1: _row_one(header),
        2: _cut_right(_title_of(issue_records), width, utf8=window_input.utf8),
        3: _cut_right(_attempt_row(facts, window_input.read_at), width, utf8=window_input.utf8),
        4: _cut_right(_engine_row(facts), width, utf8=window_input.utf8),
        5: seen_row,
        6: checked_row,
        7: _cut_right(f"{'next':<{LABEL_WIDTH}}{next_value}", width, utf8=window_input.utf8),
        8: _bar(_truth_prefix(reading), width, utf8=window_input.utf8),
    }
    needs = _needs_for(
        facts,
        window_input.issue,
        broken_since=broken_since,
        log_error=window_input.log_error,
        read_at=window_input.read_at,
    )
    parts = _needs_parts(needs, window_input.issue, width=width, utf8=window_input.utf8)
    groups = _log_groups(issue_records, window_input.read_at, width=width, utf8=window_input.utf8)
    earlier = _cut_right(f"earlier: dev-org log {window_input.issue}", width, utf8=window_input.utf8)
    window = _WindowParts(header=rows, groups=groups, needs=parts, earlier=earlier, issue=window_input.issue)
    return list(_assemble(window, height=height))


#: The delivery view draws at this width and no more (TMUX-R20).
DELIVERY_PANE_WIDTH = 80

#: A delivery window this wide or wider gets a right-hand transcript pane.
TRANSCRIPT_MIN_WIDTH = 120

#: The one column the two panes divide at (TMUX-E8).
TRANSCRIPT_DIVIDER = 1


@dataclass(frozen=True)
class DeliveryLayout:
    """How a delivery window of one width is laid out (TMUX-R20).

    ``render_width`` is the columns the left (delivery) view draws: exactly
    80 from 80 columns up, and the window's own width below that, so a view
    between 80 and 119 columns draws 80 and leaves the rest empty.
    ``transcript`` is whether a right-hand pane holds the transcript, and
    ``transcript_width`` the columns of that pane (0 when there is none).
    """

    render_width: int
    transcript: bool
    transcript_width: int


def delivery_layout(window_width: int) -> DeliveryLayout:
    """The layout of a delivery window of ``window_width`` columns (TMUX-R20).

    At 120 columns or more the window is split in two: the left pane stays
    exactly 80 columns and a right pane shows the transcript in the rest
    (one column is the divider). From 80 to 119 columns there is no second
    pane: the view draws 80 and leaves the rest empty. Below 80 there is no
    transcript either, and the view draws its own width.
    """
    width = max(window_width, 1)
    if width >= TRANSCRIPT_MIN_WIDTH:
        return DeliveryLayout(
            render_width=DELIVERY_PANE_WIDTH,
            transcript=True,
            transcript_width=width - DELIVERY_PANE_WIDTH - TRANSCRIPT_DIVIDER,
        )
    if width >= DELIVERY_PANE_WIDTH:
        return DeliveryLayout(render_width=DELIVERY_PANE_WIDTH, transcript=False, transcript_width=0)
    return DeliveryLayout(render_width=width, transcript=False, transcript_width=0)


@dataclass(frozen=True)
class _WindowParts:
    """Everything a delivery window draws, before it is fitted to the pane."""

    header: dict[int, str]
    groups: list[list[str]]
    needs: _NeedsParts
    earlier: str
    issue: int


@dataclass
class _Fit:
    """The rows still kept while a window gives way to its pane (TMUX-R14)."""

    header: dict[int, str]
    log_groups: list[list[str]]
    sentences: list[str]
    tail: list[str]
    bar_line: str
    more_line: str
    dropped_log: bool = False
    cut_sentences: bool = False

    def needs_lines(self) -> list[str]:
        """The needs block as it stands: bar, sentences, more line, commands."""
        more = [self.more_line] if self.cut_sentences else []
        return [self.bar_line, *self.sentences, *more, *self.tail]

    def total(self) -> int:
        """How many rows the kept parts take."""
        log_rows = sum(len(group) for group in self.log_groups) + int(self.dropped_log)
        return len(self.header) + log_rows + len(self.needs_lines())


def _start_fit(parts: _WindowParts) -> _Fit:
    """A fit that still keeps every part."""
    return _Fit(
        header=dict(parts.header),
        log_groups=[list(group) for group in parts.groups],
        sentences=list(parts.needs.sentence_lines),
        tail=list(parts.needs.tail_lines),
        bar_line=parts.needs.bar_line,
        more_line=f"more: dev-org show {parts.issue}",
    )


def _drop_old_log(fit: _Fit, height: int) -> None:
    """The oldest log groups go first; the ``earlier:`` line takes their place."""
    while fit.total() > height and fit.log_groups:
        fit.log_groups.pop(0)
        fit.dropped_log = True


def _drop_header_rows(fit: _Fit, height: int) -> None:
    """Header rows give way in :data:`GIVE_WAY_ORDER`, then the ``earlier:`` line."""
    for row in GIVE_WAY_ORDER:
        if fit.total() <= height:
            break
        fit.header.pop(row, None)
    if fit.total() > height:
        fit.dropped_log = False


def _cut_needs(fit: _Fit, height: int) -> None:
    """Sentences go, then the blank before the commands, then the more line.

    The commands themselves are never cut (TMUX-R14).
    """
    while fit.total() > height and fit.sentences:
        fit.sentences.pop()
        fit.cut_sentences = True
    while fit.total() > height and fit.tail[:1] == [""]:
        fit.tail.pop(0)
    if fit.total() > height:
        fit.cut_sentences = False


def _squeeze(lines: list[str], body: list[str], height: int) -> tuple[list[str], list[str]]:
    """Rows 1, 2 and the needs block on a pane too short for them.

    The needs block still ends on the last row, its sentences cut to fit.
    """
    if len(lines) + len(body) <= height:
        return lines, body
    body = body[: max(height - len(lines), 1)]
    if len(lines) + len(body) > height:
        lines = lines[: max(height - len(body), 0)]
    return lines, body


def _assemble(parts: _WindowParts, *, height: int) -> list[str]:
    """Header, log rows and needs block fitted to the pane (TMUX-R14).

    The oldest log groups go first, both rows of a narrow event together,
    and the ``earlier:`` line takes their place. Then header rows give way
    in :data:`GIVE_WAY_ORDER`. Rows 1 and 2 and the needs bar never go; a
    needs block still too tall cuts its sentences, ending them with
    ``more: dev-org show <issue>``; still too tall, that line and the blank
    before the commands go, but a command never does. Blank rows fill above
    the needs block.
    """
    fit = _start_fit(parts)
    _drop_old_log(fit, height)
    _drop_header_rows(fit, height)
    _cut_needs(fit, height)
    lines = [fit.header[row] for row in sorted(fit.header)]
    if fit.dropped_log:
        lines.append(parts.earlier)
    for group in fit.log_groups:
        lines.extend(group)
    lines, body = _squeeze(lines, fit.needs_lines(), height)
    blanks = max(height - len(lines) - len(body), 0)
    return [*lines, *[""] * blanks, *body][:height]
