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
commands; :class:`dev_org.core.tmux_sessions.TmuxSessions` is the caller
that writes the window's options. A view redraws in place: a frame starts
with the cursor-home sequence and rewrites the same rows, so repeated
drawings add nothing to scrollback (TMUX-R11), on a cadence of at most
:data:`REDRAW_INTERVAL_S` seconds (TMUX-R12).
"""

from __future__ import annotations

import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from dev_org.core.log import word_for
from dev_org.core.views.issue_state import MARKS, NOT_A_SIGN_OF_LIFE
from dev_org.core.views.log_view import STANDARD_WIDTH, WORD_WIDTH, fold
from dev_org.core.views.needs import (
    _at,
    _attempt_row,
    _engine_row,
    _Facts,
    _facts,
    _issue_records,
    _Needs,
    _needs_for,
    _next_row,
    _title_of,
    needs_kind,
    window_options,
)
from dev_org.core.views.text import CLAIMED_MARK, clean_text
from dev_org.core.views.text import moment_short as _moment_short
from dev_org.core.views.text import record_text as _clean_text

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.core.log import LogRecord

#: A view redraws within this many seconds of a new event, and at least
#: this often (TMUX-R12). The life-cycle loop that times the drawings is a
#: later slice; the interval itself is fixed here.
REDRAW_INTERVAL_S = 5

#: The truth bar reads ``stale`` when the last good read of the log is older
#: than this (TMUX-R12).
LOG_STALE_AFTER_S = 15

#: A status-line window reads ``stale`` when its ``@devorg_drawn`` is more
#: than this many seconds behind tmux's own clock (TMUX-R8).
STATUS_STALE_AFTER_S = 30

#: From this width the status line stands ``devorg`` at the right (TMUX-R5).
STATUS_RIGHT_FROM = 80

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


def starting_line(issue: int) -> str:
    """What a new pane shows until its first drawing (TMUX-R11)."""
    return f"#{issue} view starting"


def doubled(text: str) -> str:
    """Outside text made tmux-format-safe: every ``#`` doubled (TMUX-R7)."""
    return text.replace("#", "##")


@dataclass(frozen=True)
class StatusWindow:
    """One window of the devorg session, as the status line draws it.

    ``name`` is what the status line shows (``status``, ``loop`` or the issue
    number); ``mark`` is that window's mark, empty for windows 0 and 1 except
    ``loop?`` while a pause needs the operator. ``current`` and ``stale`` are
    the window's place in the line; ``waits`` says the window waits on the
    operator (it carries ``@waiting``, or is the paused ``loop`` that needs
    the operator), so it survives the narrow fallback (TMUX-R5).
    """

    name: str
    mark: str = ""
    current: bool = False
    stale: bool = False
    waits: bool = False


def status_line(
    head: str,
    windows: Sequence[StatusWindow],
    *,
    width: int,
    session: str = "devorg",
) -> str:
    """The status line of the devorg session from its head and windows (TMUX-R5).

    ``head`` is line 1 of ``dev-org status``, never cut, then one space and
    each window as its name and mark one space apart, the current window in
    brackets. Windows 0 and 1 carry no mark, except ``loop`` while a pause
    needs the operator (``loop?``). A stale window shows a space and ``stale``
    in place of its mark (TMUX-R8); when window 0 is stale the line starts
    with ``STALE:``. From 80 columns ``devorg`` stands at the right. When the
    head and the whole list do not fit the width, the list keeps only the
    windows that wait on the operator, in index order, the current one in
    brackets if it is among them (a list that still does not fit is cut by
    tmux with ``<``/``>``, never here).
    """
    width = max(width, 1)

    def token(win: StatusWindow) -> str:
        body = f"{win.name} stale" if win.stale and win.mark else f"{win.name}{win.mark}"
        return f"[{body}]" if win.current else body

    def compose(shown: Sequence[StatusWindow]) -> str:
        parts = [head, *[token(win) for win in shown]]
        return " ".join(parts)

    if any(win.name == "status" and win.stale for win in windows):
        head = f"STALE: {head}"
    line = compose(windows)
    if display_width(line) > width:
        line = compose([win for win in windows if win.waits])
    if width >= STATUS_RIGHT_FROM and display_width(line) + display_width(" " + session) <= width:
        line = line + " " * (width - display_width(line) - display_width(session)) + session
    return line


def opens_window(records: Sequence[LogRecord], issue: int) -> bool:
    """Whether this issue has a delivery window yet (TMUX-R3, TMUX-R19).

    A window opens at the first ``delivery.started``. A refusal before any
    engine runs — picked and refused, never started — opens no window; the
    overview and log windows show it instead.
    """
    return any(record.issue == issue and record.event_type == "delivery.started" for record in records)


def delivery_ended(records: Sequence[LogRecord], issue: int) -> bool:
    """Whether the delivery a window shows has ended, so it stops refreshing (t-GH-769).

    A delivery window stops refreshing — and a reconcile closes it — once a
    ``cleanup.done`` is recorded for the issue (TMUX-R3, TMUX-R22): it merged
    and was cleaned up, or ended with nothing left for the operator. A refusal
    before any engine ran opens no window, so it is never "ended" here either.
    A view that keeps running as one process reads this at the top of each
    round and stops the round when it is true.
    """
    return any(record.issue == issue and record.event_type == "cleanup.done" for record in records)


class ViewLoop:
    """One view as one process (TMUX-R12, TMUX-R22, t-GH-769).

    A pane that refreshes runs one dev-org process that does its own redraws
    on a fixed cadence — never an endless shell loop that starts a fresh
    dev-org command (and loads the whole program, reads the whole trace, and
    asks the database) every round. ``refresh`` does one round: it reads only
    what is new since the loop's last round, draws the frame in place, and
    returns ``True`` to keep going or ``False`` to stop — a delivery that has
    ended, or a view that cannot read. ``sleep`` paces the redraws and is
    injectable so a test runs without waiting.
    """

    def __init__(
        self,
        refresh: Callable[[], bool],
        *,
        interval: float = REDRAW_INTERVAL_S,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Bind one round of the view; ``refresh`` answers whether it continues."""
        self._refresh = refresh
        self._interval = interval
        self._sleep = sleep

    def run(self) -> None:
        """Refresh in place at most every ``interval`` seconds until the view stops."""
        while True:
            if not self._refresh():
                return
            self._sleep(self._interval)


def in_place_frame(lines: Sequence[str], *, clear: bool = False) -> str:
    """One drawing-in-place frame: cursor home, the rows, clear to the end.

    A pane process writes this frame to its own terminal and then writes it
    again for the next drawing: the cursor returns home first, so no row
    scrolls away and scrollback does not grow (TMUX-R11). ``clear`` wipes
    the screen first, for the very first frame.
    """
    head = "\033[H\033[2J" if clear else "\033[H"
    return head + "\r\n".join(clean_text(line) for line in lines) + "\033[J"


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


def _last_sign_time(
    issue_records: Sequence[LogRecord], current: int | None, read_at: datetime
) -> datetime | None:
    """The newest sign of life in the current attempt (the vocabulary).

    The engine's own signs end with its turn: events after ``engine done``
    are dev-org checking, and move ``checked``, never ``seen`` (TMUX-E18).
    """
    ended_at: int | None = None
    for index, record in enumerate(issue_records):
        if record.event_type == "session.ended" and record.attempt == current:
            ended_at = index
    pool = issue_records[: ended_at + 1] if ended_at is not None else issue_records
    moments = [
        moment
        for record in pool
        if (current is None or record.attempt == current)
        and record.event_type not in NOT_A_SIGN_OF_LIFE
        and (moment := _at(record, read_at)) is not None
    ]
    return max(moments) if moments else None


def _seen_row_value(
    issue_records: Sequence[LogRecord], facts: _Facts, read_at: datetime, *, narrow: bool
) -> tuple[str, bool]:
    """Row 5's value and whether its text is a path: seen, from its own events."""
    sign_at = _last_sign_time(issue_records, facts.current_attempt, read_at)
    if sign_at is None:
        return "nothing yet", False
    candidates = [
        record
        for record in issue_records
        if record.event_type in SEEN_EVENTS
        and record.attempt == facts.current_attempt
        and (moment := _at(record, read_at)) is not None
        and moment <= sign_at
    ]
    if not candidates:
        return "nothing yet", False
    record = candidates[-1]
    word = clean_text(record.word or word_for(record.event_type, record.payload))
    text = _clean_text(record.text)
    when = _moment_short(sign_at, read_at)
    if narrow and word in NARROW_DROPPED_WORDS:
        return f"{when} {text}".strip(), record.event_type == "work.edited"
    return f"{when} {word} {text}".strip(), record.event_type == "work.edited"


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
    word = clean_text(record.word or word_for(record.event_type, record.payload))
    text = _clean_text(record.text)
    if narrow and word in NARROW_DROPPED_WORDS:
        return f"{when} {text}".strip(), False
    return f"{when} {word} {text}".strip(), False


def _state_change_time(
    issue_records: Sequence[LogRecord], facts: _Facts, read_at: datetime
) -> datetime | None:
    """When the delivery entered the state row 1 names (TMUX-R15)."""
    chosen: LogRecord | None = None
    if facts.state == "done":
        ended = [r for r in issue_records if r.event_type in {"pr.merged", "issue.closed"}]
        chosen = ended[-1] if ended else None
    elif facts.state == "quiet":
        sign_at = _last_sign_time(issue_records, facts.current_attempt, read_at)
        if sign_at is not None:
            return sign_at
    elif facts.state == "checking":
        opened = [r for r in issue_records if r.event_type == "pr.opened"]
        chosen = opened[-1] if opened else facts.started
    elif facts.state == "running":
        chosen = facts.started
    elif facts.state in {"needs you", "partial"}:
        chosen = facts.open_ask or facts.finished
    elif facts.state in {"failed", "waiting"}:
        chosen = facts.finished
    if chosen is None and issue_records:
        chosen = issue_records[-1]
    return _at(chosen, read_at) if chosen is not None else None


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


def _row_one(  # noqa: PLR0913 - one argument per input the caller owns
    facts: _Facts,
    issue_records: Sequence[LogRecord],
    issue: int,
    *,
    width: int,
    read_at: datetime,
    utf8: bool,
    broken_since: datetime | None,
) -> str:
    """Row 1: mark, ``#<issue>`` and state word, with since at the last column."""
    if broken_since is not None:
        left = f"#{issue} view broken"
        right = f"since {_moment_short(broken_since, read_at)}"
    else:
        mark = MARKS.get(facts.state, MARKS["ready"])[0 if utf8 else 1]
        left = f"{mark} #{issue} {facts.state}"
        change = _state_change_time(issue_records, facts, read_at)
        right = f"since {_moment_short(change, read_at)}" if change is not None else ""
    if not right:
        return _cut_right(left, width, utf8=utf8)
    if display_width(left) + 1 + display_width(right) <= width:
        gap = width - display_width(left) - display_width(right)
        return left + " " * gap + right
    room_left = max(width - display_width(right) - 1, 1)
    return _cut_right(left, room_left, utf8=utf8) + " " + right


def _seen_checked_rows(  # noqa: PLR0913 - one argument per input the caller owns
    issue_records: Sequence[LogRecord],
    facts: _Facts,
    *,
    width: int,
    read_at: datetime,
    utf8: bool,
    broken_since: datetime | None,
) -> tuple[str, str]:
    """Rows 5 and 6: seen and checked, from different events, never copied."""
    narrow = width < STANDARD_WIDTH
    if broken_since is not None:
        unknown = f"unknown since {_moment_short(broken_since, read_at)}"
        return (
            _cut_right(f"{'seen':<{LABEL_WIDTH}}{unknown}", width, utf8=utf8),
            _cut_right(f"{'checked':<{LABEL_WIDTH}}{unknown}", width, utf8=utf8),
        )
    seen_value, seen_is_path = _seen_row_value(issue_records, facts, read_at, narrow=narrow)
    checked_value, checked_is_path = _checked_row_value(issue_records, facts, read_at, narrow=narrow)
    return (
        _labelled_seen_checked("seen", seen_value, width=width, utf8=utf8, is_path=seen_is_path),
        _labelled_seen_checked("checked", checked_value, width=width, utf8=utf8, is_path=checked_is_path),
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


def render_delivery_window(  # noqa: PLR0913 - one argument per input the caller owns
    records: Sequence[LogRecord],
    issue: int,
    *,
    width: int,
    height: int,
    read_at: datetime,
    last_good_read_at: datetime | None = None,
    read_failed: bool = False,
    failed_since: datetime | None = None,
    log_error: str | None = None,
    utf8: bool = True,
) -> list[str]:
    """The delivery window of one issue: exactly ``height`` rows, none wrapping.

    ``records`` is the whole log as last read; the window shows this issue's
    own records only, besides the loop's pause and stop. ``read_at`` is the
    moment of drawing in the zone the window names. ``last_good_read_at``
    is the view's last good read of the log; ``read_failed`` and
    ``failed_since`` say the read failed and since when, for a broken view
    (TMUX-E16). The result is drawn again in place at the next drawing;
    nothing here scrolls.
    """
    width = max(width, 1)
    height = max(height, 1)
    issue_records = _issue_records(records, issue)
    facts = _facts(records, issue_records, read_at=read_at)

    if read_failed:
        log_state = "unreachable"
        read_moment = last_good_read_at or failed_since or read_at
        broken_since = failed_since or last_good_read_at or read_at
    elif last_good_read_at is not None and read_at - last_good_read_at > timedelta(seconds=LOG_STALE_AFTER_S):
        log_state = "stale"
        read_moment = last_good_read_at
        broken_since = None
    else:
        log_state = "ok"
        read_moment = last_good_read_at or read_at
        broken_since = None

    zone = read_moment.tzname() or ""
    truth_prefix = f"-- log {log_state}, read {read_moment:%H:%M:%S} {zone}".rstrip()
    seen_row, checked_row = _seen_checked_rows(
        issue_records, facts, width=width, read_at=read_at, utf8=utf8, broken_since=broken_since
    )
    if broken_since is not None:
        next_value = f"unknown since {_moment_short(broken_since, read_at)}"
    else:
        next_value = _next_row(records, issue_records, facts, issue)
    header: dict[int, str] = {
        1: _row_one(
            facts,
            issue_records,
            issue,
            width=width,
            read_at=read_at,
            utf8=utf8,
            broken_since=broken_since,
        ),
        2: _cut_right(_title_of(issue_records), width, utf8=utf8),
        3: _cut_right(_attempt_row(facts, read_at), width, utf8=utf8),
        4: _cut_right(_engine_row(facts), width, utf8=utf8),
        5: seen_row,
        6: checked_row,
        7: _cut_right(f"{'next':<{LABEL_WIDTH}}{next_value}", width, utf8=utf8),
        8: _bar(truth_prefix, width, utf8=utf8),
    }
    needs = _needs_for(facts, issue, broken_since=broken_since, log_error=log_error, read_at=read_at)
    parts = _needs_parts(needs, issue, width=width, utf8=utf8)
    groups = _log_groups(issue_records, read_at, width=width, utf8=utf8)
    earlier = _cut_right(f"earlier: dev-org log {issue}", width, utf8=utf8)
    return list(_assemble(header, groups, parts, earlier=earlier, issue=issue, height=height))


# ---------------------------------------------------------------------------
# The overview window (window 0, TMUX-R13)
# ---------------------------------------------------------------------------

#: The blocks a tall overview shrinks to their heading first, in this order:
#: TODAY first, then NEXT, CHECKING and RUNNING (TMUX-R13).
OVERVIEW_SHRINK_ORDER = ("TODAY", "NEXT", "CHECKING", "RUNNING")

#: The four counted blocks, in the order ``dev-org status`` prints them.
OVERVIEW_BLOCK_ORDER = ("RUNNING", "CHECKING", "NEXT", "TODAY")

#: The heading of the one block that is never shortened to let another fit.
NEEDS_HEADING = "NEEDS YOU"

#: The last row of an overview too tall for its pane: ``and N more: ...``.
OVERVIEW_MORE = "dev-org status"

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


def overview_read_line(what: str, moment: datetime) -> str:
    """Window 0's read line: ``what, read HH:MM:SS <zone>`` (TMUX-R13).

    ``dev-org status`` names the minute; the overview names the second too,
    so a stuck view shows itself (TMUX-E4).
    """
    # The operator's clock is Europe/Oslo regardless of the host's timezone
    # (CI runs UTC, the rig runs CET): an explicit zone keeps the read line
    # stable and signal-correct on every host (Dec 2026: CI failed with
    # "08:31:00 UTC" where the test expects "09:31:00 CET").
    local = moment.astimezone(ZoneInfo("Europe/Oslo"))
    zone = local.tzname() or ""
    when = f"{local:%H:%M:%S} {zone}".strip()
    return f"{what}, read {when}"


def _overview_with_seconds(lines: Sequence[str], read_at: datetime) -> list[str]:
    """The status lines with their read line redrawn to the second.

    ``dev-org status`` names the minute; window 0 names the second, so a
    view that stopped drawing shows itself (TMUX-R13). The read line is the
    one that says ``, read `` — line 2 of the view.
    """
    out = list(lines)
    for index, line in enumerate(out):
        if ", read " in line:
            what = line.split(", read ", 1)[0].rstrip()
            out[index] = overview_read_line(what, read_at)
            break
    return out


def _overview_sections(
    lines: Sequence[str],
) -> tuple[list[str], dict[str, tuple[str, list[str]]], tuple[str, list[str]] | None]:
    """Split status lines into the head, the four blocks, and NEEDS YOU.

    The head is everything before the first counted block: line 1, the read
    line, the loop header and its blank. Each block is ``(heading, body)``
    named by its heading word; NEEDS YOU is ``(heading, body)`` or None when
    the view carries none. The blank line before NEEDS YOU is not part of
    any block's body: it separates the blocks from what needs you.
    """
    heading_at: dict[str, int] = {}
    for index, raw in enumerate(lines):
        text = raw.rstrip()
        for name in (*OVERVIEW_BLOCK_ORDER, NEEDS_HEADING):
            if text.startswith(f"{name} "):
                heading_at.setdefault(name, index)
    ordered = sorted(heading_at.items(), key=lambda item: item[1])
    if not ordered:
        return list(lines), {}, None
    head = list(lines[: ordered[0][1]])
    blocks: dict[str, tuple[str, list[str]]] = {}
    needs: tuple[str, list[str]] | None = None
    for position, (name, start) in enumerate(ordered):
        end = ordered[position + 1][1] if position + 1 < len(ordered) else len(lines)
        body = list(lines[start + 1 : end])
        while body and body[-1].strip() == "":
            body.pop()
        if name == NEEDS_HEADING:
            needs = (lines[start], body)
        else:
            blocks[name] = (lines[start], body)
    return head, blocks, needs


def _needs_items(body: Sequence[str]) -> list[list[str]]:
    """One list per needs-you item: its mark line and the indented lines under it.

    An item starts at a line that is not indented two columns (the mark and
    the issue number); the fact line and the commands stand indented under
    it (CLI-R12).
    """
    items: list[list[str]] = []
    current: list[str] = []
    for line in body:
        if line and not line.startswith("  ") and current:
            items.append(current)
            current = []
        current.append(line)
    if current:
        items.append(current)
    return items


def _overview_show(
    head: Sequence[str],
    blocks: dict[str, tuple[str, list[str]]],
    needs: tuple[str, list[str]] | None,
    *,
    dropped: frozenset[str],
    needs_lines: list[str] | None = None,
) -> list[str]:
    """The overview rows: the head, the blocks, and NEEDS YOU below a blank.

    ``dropped`` names the blocks whose bodies give way (their headings stay).
    ``needs_lines`` replaces the full needs body when NEEDS YOU itself is too
    tall: it is the needs that fit and, when some are left out, their row
    ``and N more: dev-org status`` standing in their place (TMUX-R13).
    """
    out = list(head)
    for name in OVERVIEW_BLOCK_ORDER:
        if name not in blocks:
            continue
        heading, body = blocks[name]
        out.append(heading)
        if name not in dropped:
            out.extend(body)
    if needs is not None:
        heading, _body = needs
        out.append("")
        out.append(heading)
        out.extend(needs_lines if needs_lines is not None else needs[1])
    return out


def _overview_pad(lines: Sequence[str], height: int) -> list[str]:
    """The overview at exactly ``height`` rows: blank rows pad a short view."""
    rows = list(lines[:height])
    if len(rows) < height:
        rows.extend([""] * (height - len(rows)))
    return rows


def render_overview(lines: Sequence[str], *, height: int, read_at: datetime | None = None) -> list[str]:
    """Fit the status lines a caller drew into exactly ``height`` rows.

    Window 0 shows what ``dev-org status`` prints at the pane's width, with
    seconds in the read time (TMUX-R13): ``read_at`` redraws the read line
    as ``overview_read_line`` so a stuck view shows itself. When the lines
    are taller than the pane, TODAY, NEXT, CHECKING and RUNNING shrink to
    their heading, in that order, until the view fits; NEEDS YOU is never
    shortened to let another block in. When NEEDS YOU alone is taller than
    the pane, the needs that fit stand, oldest first, and the last row reads
    ``and N more: dev-org status``. Blank rows pad the result to ``height``
    rows, so a redraw in place leaves no stale row behind.
    """
    height = max(height, 1)
    if read_at is not None:
        lines = _overview_with_seconds(lines, read_at)
    head, blocks, needs = _overview_sections(lines)
    if not blocks and needs is None:
        return _overview_pad(lines, height)
    dropped: set[str] = set()
    for name in OVERVIEW_SHRINK_ORDER:
        if len(_overview_show(head, blocks, needs, dropped=frozenset(dropped))) <= height:
            break
        if name in blocks:
            dropped.add(name)
    if len(_overview_show(head, blocks, needs, dropped=frozenset(dropped))) <= height:
        return _overview_pad(_overview_show(head, blocks, needs, dropped=frozenset(dropped)), height)
    items = _needs_items(needs[1]) if needs is not None else []
    keep = len(items)

    def needs_tail(shown: int) -> list[str]:
        kept = [line for item in items[:shown] for line in item]
        more = len(items) - shown
        if more:
            kept.append(f"and {more} more: {OVERVIEW_MORE}")
        return kept

    while (
        keep
        and len(_overview_show(head, blocks, needs, dropped=frozenset(dropped), needs_lines=needs_tail(keep)))
        > height
    ):
        keep -= 1
    return _overview_pad(
        _overview_show(head, blocks, needs, dropped=frozenset(dropped), needs_lines=needs_tail(keep)),
        height,
    )


def _assemble(  # noqa: C901, PLR0913 - the give-way order is one pass over the parts
    header: dict[int, str],
    groups: list[list[str]],
    parts: _NeedsParts,
    *,
    earlier: str,
    issue: int,
    height: int,
) -> list[str]:
    """Header, log rows and needs block fitted to the pane (TMUX-R14).

    The oldest log groups go first, both rows of a narrow event together,
    and the ``earlier:`` line takes their place. Then header rows give way
    in :data:`GIVE_WAY_ORDER`. Rows 1 and 2 and the needs bar never go; a
    needs block still too tall cuts its sentences, ending them with
    ``more: dev-org show <issue>``; still too tall, that line and the blank
    before the commands go, but a command never does. Blank rows fill above
    the needs block.
    """
    remaining_header = dict(header)
    log_groups = [list(group) for group in groups]
    dropped_log = False
    sentences = list(parts.sentence_lines)
    tail = list(parts.tail_lines)
    cut_sentences = False

    def needs_lines() -> list[str]:
        lines = [parts.bar_line, *sentences]
        if cut_sentences:
            lines.append(f"more: dev-org show {issue}")
        lines.extend(tail)
        return lines

    def total() -> int:
        log_rows = sum(len(group) for group in log_groups) + (1 if dropped_log else 0)
        return len(remaining_header) + log_rows + len(needs_lines())

    while total() > height and log_groups:
        log_groups.pop(0)
        dropped_log = True
    for row in GIVE_WAY_ORDER:
        if total() <= height:
            break
        remaining_header.pop(row, None)
    if total() > height and dropped_log:
        dropped_log = False
    while total() > height and sentences:
        sentences.pop()
        cut_sentences = True
    # Still too tall: the blank before the commands goes, then the more
    # line. The commands themselves are never cut (TMUX-R14).
    while total() > height and tail and tail[0] == "":
        tail.pop(0)
    if total() > height:
        cut_sentences = False
    lines: list[str] = [remaining_header[row] for row in sorted(remaining_header)]
    if dropped_log:
        lines.append(earlier)
    for group in log_groups:
        lines.extend(group)
    body = needs_lines()
    if len(lines) + len(body) > height:
        # The pane cannot hold rows 1, 2 and the needs block: the needs
        # block still ends on the last row, its sentences cut to fit.
        keep = max(height - len(lines), 1)
        body = body[:keep] if len(body) > keep else body
        if len(lines) + len(body) > height:
            lines = lines[: max(height - len(body), 0)]
    blanks = max(height - len(lines) - len(body), 0)
    return [*lines, *[""] * blanks, *body][:height]


__all__ = [
    "DELIVERY_PANE_WIDTH",
    "GIVE_WAY_ORDER",
    "LOG_STALE_AFTER_S",
    "NEEDS_HEADING",
    "OVERVIEW_BLOCK_ORDER",
    "OVERVIEW_MORE",
    "OVERVIEW_SHRINK_ORDER",
    "REDRAW_INTERVAL_S",
    "STATUS_RIGHT_FROM",
    "STATUS_STALE_AFTER_S",
    "TRANSCRIPT_MIN_WIDTH",
    "DeliveryLayout",
    "StatusWindow",
    "ViewLoop",
    "clean_text",
    "delivery_ended",
    "delivery_layout",
    "display_width",
    "doubled",
    "in_place_frame",
    "needs_kind",
    "opens_window",
    "overview_read_line",
    "render_delivery_window",
    "render_overview",
    "starting_line",
    "status_line",
    "window_options",
]
