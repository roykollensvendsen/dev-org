"""The shared view vocabulary: width, marks, times and truth (CLI-R14 to R20).

Every command-line view answers the same questions the same way. These tests
pin the vocabulary itself: how wide a view is and what its narrow form is,
what a state looks like in both scripts and when it may carry colour, how
times and ages are cut down, and what a view says when a source was lost or
when only the engine spoke. They know nothing of issues or deliveries, as the
module under test knows nothing of them.
"""

# ruff: noqa: DTZ001 - a naive moment is local wall-clock time, by the module's contract

from __future__ import annotations

import io
import os
from datetime import UTC, datetime, timedelta, timezone
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

from dev_org.entries.cli.cli_view import (
    MARKS,
    NARROW_WIDTH,
    QUIET_AFTER,
    STALE_AFTER,
    STANDARD_WIDTH,
    Loop,
    Source,
    SourceState,
    age,
    alarm,
    ascii_marks,
    at_least,
    claimed,
    clock,
    colour_allowed,
    cut,
    date,
    day,
    display_width,
    duration,
    header,
    limit,
    liveness,
    mark,
    moment_short,
    names_utf8,
    needed_count,
    paint,
    read_line,
    source_lines,
    state_label,
    state_word,
    unknown,
    view_width,
    wrap,
    zone_name,
)

NOW = datetime(2026, 12, 2, 9, 31, 0)


class Stream(io.StringIO):
    """A stdout double: a terminal or not, and a file descriptor when one."""

    def __init__(self, *, terminal: bool, fileno: int = 1) -> None:
        """Set whether it is a terminal and which descriptor it names."""
        super().__init__()
        self._terminal = terminal
        self._fileno = fileno

    def isatty(self) -> bool:
        """Whether this stream is a terminal."""
        return self._terminal

    def fileno(self) -> int:
        """The descriptor the terminal size is read from."""
        return self._fileno


# The width of a view


def test_the_width_is_the_terminals_or_columns_or_eighty(monkeypatch: pytest.MonkeyPatch) -> None:
    """The terminal wins; without one COLUMNS decides; without that, 80."""
    monkeypatch.setattr(os, "get_terminal_size", lambda _fd: os.terminal_size((120, 24)))
    assert view_width(stream=Stream(terminal=True)) == STANDARD_WIDTH
    assert view_width(stream=Stream(terminal=False), environ={"COLUMNS": "90"}) == STANDARD_WIDTH
    assert view_width(stream=Stream(terminal=False), environ={}) == STANDARD_WIDTH
    # Never more than 80, however wide the terminal is.
    monkeypatch.setattr(os, "get_terminal_size", lambda _fd: os.terminal_size((200, 24)))
    assert view_width(stream=Stream(terminal=True)) == STANDARD_WIDTH


def test_a_width_under_eighty_or_the_flag_gives_the_narrow_form(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Less than 80 columns, or --narrow, is the same view at 40 columns."""
    monkeypatch.setattr(os, "get_terminal_size", lambda _fd: os.terminal_size((60, 24)))
    assert view_width(stream=Stream(terminal=True)) == NARROW_WIDTH
    assert view_width(stream=Stream(terminal=False), environ={"COLUMNS": "40"}) == NARROW_WIDTH
    # --narrow is 40 even when the screen is wide, and even when it is narrower.
    assert view_width(narrow=True, columns=120) == NARROW_WIDTH
    assert view_width(narrow=True, columns=20) == NARROW_WIDTH
    # 79 is narrow, 80 is not.
    assert view_width(columns=79) == NARROW_WIDTH
    assert view_width(columns=80) == STANDARD_WIDTH


def test_a_mark_and_an_ellipsis_take_one_column() -> None:
    """A mark, an ellipsis and a letter are one column; a wide character two."""
    assert display_width("●") == 1
    assert display_width("…") == 1
    assert display_width("a") == 1
    assert display_width("漢") == 2
    assert display_width("e\u0301") == 1  # a combining accent takes no column


def test_a_title_is_cut_to_the_width_with_an_ellipsis() -> None:
    """A title that does not fit keeps one column less and ends with …."""
    title = "Prices show two decimals everywhere"
    for width in (10, 20, 30):
        cut_title = cut(title, width)
        assert display_width(cut_title) <= width
        assert cut_title.endswith("…")
        assert cut_title[:-1] == title[: len(cut_title) - 1]
    assert cut(title, 80) == title
    assert cut("a title  ", 80) == "a title"  # trailing spaces dropped
    assert cut("a title", 0) == ""


def test_a_cut_title_where_the_locale_is_not_utf8_keeps_three_columns_less() -> None:
    """The ASCII cut ends with ... so it keeps three columns less (CLI-R15)."""
    title = "Prices show two decimals everywhere"
    utf8 = cut(title, 20)
    ascii_cut = cut(title, 20, ascii_marks=True)
    assert ascii_cut.endswith("...")
    assert display_width(ascii_cut) <= 20
    # "..." takes two columns more than "…", so it keeps two characters less.
    assert len(ascii_cut[:-3]) == len(utf8[:-1]) - 2


def test_a_long_line_wraps_under_its_text() -> None:
    """A wrapped line goes on under the first character it continues."""
    question = (
        "Which payment provider should invoices use: the card provider's own "
        "invoice product, or a separate one?"
    )
    lines = wrap(question, 40, indent=2)
    assert all(display_width(line) <= 40 for line in lines)
    assert not lines[0].startswith(" ")
    assert all(line.startswith("  ") for line in lines[1:])
    assert " ".join(line.strip() for line in lines) == question


def test_a_word_longer_than_the_room_is_broken_not_dropped() -> None:
    """A long word is broken at the edge, so no text is lost to the width."""
    lines = wrap("x" * 25, 10)
    assert all(display_width(line) <= 10 for line in lines)
    assert "".join(lines) == "x" * 25


# Marks and colour


def test_every_state_is_its_mark_and_word() -> None:
    """No fact lives only in a mark: every state says its word too."""
    for entry in MARKS:
        label = state_label(entry.state)
        assert entry.utf8 in label
        assert entry.word in label
        assert state_word(entry.state) == entry.word
        assert mark(entry.state) == entry.utf8
        assert mark(entry.state, ascii_marks=True) == entry.ascii
    # The vocabulary's own examples.
    assert mark("running") == "●"
    assert mark("running", ascii_marks=True) == "*"
    assert mark("waiting") == "…"
    assert mark("waiting", ascii_marks=True) == "."
    assert state_label("needs you") == "? needs you"


def test_a_state_may_be_named_with_a_dash_or_a_space() -> None:
    """`needs-you`, `needs_you` and `needs you` are one state."""
    assert mark("needs-you") == mark("needs you") == "?"


def test_colour_only_on_a_terminal_and_never_with_no_color() -> None:
    """Colour is for a terminal, and NO_COLOR always wins."""
    assert colour_allowed(stream=Stream(terminal=True), environ={})
    assert not colour_allowed(stream=Stream(terminal=False), environ={})
    assert not colour_allowed(stream=Stream(terminal=True), environ={"NO_COLOR": "1"})
    assert not colour_allowed(stream=Stream(terminal=True), environ={"NO_COLOR": ""})
    painted = paint("x", "blue", enabled=True)
    assert painted != "x"
    assert painted.endswith("\033[0m")
    assert paint("x", "blue", enabled=False) == "x"


def test_the_ascii_marks_where_the_locale_is_not_utf8() -> None:
    """LC_ALL, else LC_CTYPE, else LANG decides the script."""
    assert names_utf8({"LANG": "en_US.UTF-8"})
    assert names_utf8({"LANG": "C", "LC_CTYPE": "nb_NO.utf8"})
    assert not names_utf8({"LANG": "C"})
    assert not names_utf8({})
    # LC_ALL wins even when LANG names UTF-8.
    assert not names_utf8({"LC_ALL": "C", "LANG": "en_US.UTF-8"})
    # An empty variable is unset, as POSIX reads it.
    assert names_utf8({"LC_ALL": "", "LANG": "en_US.UTF-8"})
    assert ascii_marks({"LANG": "C"})
    assert not ascii_marks({"LANG": "en_US.UTF-8"})


# Times


def test_a_view_names_the_zone_once() -> None:
    """A read line gives HH:MM and the zone, and the zone appears once."""
    line = read_line("example/shop", NOW)
    assert line.startswith("example/shop, read 09:31")
    zone = zone_name(NOW)
    assert zone  # CET, CEST or whatever zone the operator is in
    assert line.endswith(zone)
    assert line.count(zone) == 1


def test_an_age_has_one_unit() -> None:
    """Ages are cut down to one unit."""
    assert age(0) == "0s ago"
    assert age(59) == "59s ago"
    assert age(60) == "1m ago"
    assert age(41 * 60 + 59) == "41m ago"
    assert age(3 * 3600 + 59 * 60) == "3h ago"


def test_a_duration_has_two_units_with_the_second_in_two_digits() -> None:
    """A duration keeps its two largest units: 9m 58s, 5m 05s, 1h 05m."""
    assert duration(38) == "38s"
    assert duration(9 * 60 + 58) == "9m 58s"
    assert duration(5 * 60 + 5) == "5m 05s"
    assert duration(30 * 60) == "30m 00s"
    assert duration(65 * 60) == "1h 05m"
    assert duration(3600) == "1h 00m"


def test_a_limit_keeps_its_own_unit() -> None:
    """A limit reads in one unit: of 30m, of 1h, of 90s."""
    assert limit(30 * 60) == "30m"
    assert limit(3600) == "1h"
    assert limit(90) == "90s"


def test_another_day_is_named() -> None:
    """Today is a clock; yesterday and older days are named."""
    now = NOW
    assert clock(NOW) == "09:31"
    assert day(NOW - timedelta(days=1), now=now) == "yesterday"
    assert day(datetime(2026, 11, 30, 16, 40), now=now) == "30 Nov"
    assert day(NOW, now=now) == "today"
    assert moment_short(NOW, now=now) == "09:31"
    yesterday = datetime(2026, 12, 1, 16, 40)
    assert moment_short(yesterday, now=now) == "yesterday 16:40"
    older = datetime(2026, 11, 30, 16, 40)
    assert moment_short(older, now=now) == "30 Nov 16:40"
    last_year = datetime(2025, 11, 30, 16, 40)
    assert moment_short(last_year, now=now) == "30 Nov 2025 16:40"
    assert date(datetime(2026, 12, 2)) == "2 Dec 2026"


def test_a_moment_is_read_in_local_time() -> None:
    """Two spellings of one instant read the same, in the operator's zone."""
    utc = datetime(2026, 12, 2, 8, 31, tzinfo=UTC)
    elsewhere = utc.astimezone(timezone(timedelta(hours=2)))
    assert clock(utc) == clock(elsewhere)
    # A naive moment is already local wall-clock time.
    naive = datetime(2026, 12, 2, 9, 31)
    assert clock(naive) == "09:31"


# Truth


def test_the_header_names_the_loop_then_the_sources() -> None:
    """The loop first, then the sources in order, then a command if needed."""
    sources = [Source("board"), Source("log"), Source("engine")]
    assert header(Loop("running"), sources) == ["loop running; board, log, engine ok"]
    assert header(Loop("stopped", at=NOW), sources) == [
        "loop stopped at 09:31, as you asked",
        "board, log, engine ok",
        "  dev-org start",
    ]
    paused = header(Loop("paused", at=NOW, cause="the model provider has no credit left"), sources)
    assert paused[0].startswith("loop paused since 09:31:")
    assert paused[1] == "the model provider has no credit left"
    assert paused[2] == "board, log, engine ok"
    lost = header(Loop("lost", at=NOW), sources)
    assert lost[0] == "the loop ended at 09:31 without a stop"
    assert lost[-1] == "  dev-org start"


def test_a_stale_source_names_its_last_read() -> None:
    """Past two looks a source is stale and says when it last read."""
    now = NOW
    fresh = Source("board", read_at=now - timedelta(seconds=30))
    stale = Source("board", read_at=now - timedelta(seconds=STALE_AFTER.total_seconds() + 30))
    assert fresh.effective_state(now=now) is SourceState.OK
    assert source_lines(fresh, now=now) == []
    assert stale.effective_state(now=now) is SourceState.STALE
    assert stale.read_at is not None
    assert source_lines(stale, now=now) == [f"board stale, read {clock(stale.read_at)}"]


def test_a_lost_source_gives_its_alarm_and_header() -> None:
    """Unreachable names since when and why; the alarm leads line 1."""
    since = NOW - timedelta(minutes=3)
    log = Source("log", SourceState.UNREACHABLE, since=since, reason="connection refused")
    assert source_lines(log) == [f"log unreachable since {clock(since)}:", "connection refused"]
    sources = [Source("board"), log, Source("engine")]
    assert alarm(2, loop=Loop("running"), sources=sources, complete=False) == (
        "LOG DOWN: at least 2 need you"
    )


def test_the_alarm_word_is_the_first_that_holds() -> None:
    """The list is closed and ordered; a chosen stop is in small letters."""
    log_down = Source("log", SourceState.UNREACHABLE)
    assert alarm(2, loop=Loop("lost")) == "LOOP LOST: 2 need you"
    assert alarm(2, loop=Loop("paused"), sources=[log_down]) == "LOOP PAUSED: 2 need you"
    assert alarm(2, loop=Loop("running"), sources=[log_down]) == "LOG DOWN: 2 need you"
    assert alarm(2, loop=Loop("stopped")) == "loop stopped: 2 need you"
    assert alarm(1, loop=Loop("running")) == "1 needs you"
    assert alarm(0, loop=Loop("running")) == "0 need you"


def test_a_fact_only_a_lost_source_knows_is_never_zero() -> None:
    """Unknown since, and at least, instead of a made-up zero."""
    assert unknown(NOW) == "unknown since 09:31"
    assert unknown() == "unknown"
    assert at_least(2) == "at least 2"
    assert needed_count(2, complete=False) == "at least 2 need you"


def test_what_only_the_engine_reported_is_claimed() -> None:
    """The engine's word ends with (claimed), never as a verified fact."""
    line = claimed("30m 00s, 96k tokens, USD 0.27")
    assert line.endswith("(claimed)")
    assert line.startswith("30m 00s")


def test_an_issue_is_running_only_in_flight_and_quiet_after_ten_minutes() -> None:
    """Running is in flight; ten minutes without a sign of life is quiet."""
    now = NOW
    assert liveness(in_flight=True, last_sign=now - timedelta(seconds=20), now=now) == "running"
    assert liveness(in_flight=True, last_sign=now - QUIET_AFTER, now=now) == "quiet"
    assert liveness(in_flight=True, last_sign=now - QUIET_AFTER + timedelta(seconds=1), now=now) == "running"
    # Not in flight: ended, however old the last sign is.
    assert liveness(in_flight=False, last_sign=now - timedelta(hours=1), now=now) == "ended"
    # No sign of life at all yet: still running, not quiet.
    assert liveness(in_flight=True, last_sign=None, now=now) == "running"


def test_a_state_label_is_kept_whole_in_a_narrow_view() -> None:
    """The mark and the state word are never cut (the vocabulary)."""
    for entry in MARKS:
        label = state_label(entry.state)
        assert display_width(label) <= NARROW_WIDTH
