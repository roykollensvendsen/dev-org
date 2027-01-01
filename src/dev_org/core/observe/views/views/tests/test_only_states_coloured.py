"""Only a state's mark and word are coloured in the tmux views (TMUX-R9, issue #6286).

One fixture of three deliveries (#12 done, #13 running, #14 failed) is drawn
as the status line, a delivery window per issue and the overview. With
colour on, every colour escape must hold a mark or its state word at its
place, and each state must read the same colour in every window. With
colour off, no window holds an escape at all.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from tests.test_tmux import _USED as _ANY_USED
from tests.test_tmux import READ_AT as _ANY_READ_AT
from tests.test_tmux import _picked as _any_picked
from tests.test_tmux import _started as _any_started
from tests.test_tmux import _story13 as _any_story13
from tests.test_tmux import _win_rec as _any_win_rec

from dev_org.core.observe.views.views import overview, windows
from dev_org.core.observe.views.views.issue_state import issue_mark
from dev_org.core.observe.views.views.state_colour import MARK_STATES, STATE_COLOURS, TMUX_COLOUR_NAMES

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.observe.log.log import LogRecord

#: The window stories' own record makers, typed for this test (tests/test_tmux.py).
READ_AT = _ANY_READ_AT
_USED = cast("dict[str, object]", _ANY_USED)
_win_rec = cast("Callable[..., LogRecord]", _any_win_rec)
_picked = cast("Callable[..., LogRecord]", _any_picked)
_started = cast("Callable[..., LogRecord]", _any_started)
_story13 = cast("Callable[[], list[LogRecord]]", _any_story13)

#: A terminal colour around its text, and a tmux style around its text.
_ANSI_SPAN = re.compile(r"\033\[(\d+)m(.*?)\033\[0m")
_TMUX_SPAN = re.compile(r"#\[fg=(\w+)\](.*?)#\[default\]")

#: Any escape left once the frame's own cursor codes are taken away.
_ANY_COLOUR = re.compile(r"\033\[|#\[")

#: The cursor codes of a frame drawn in place (TMUX-R11), which are not colour.
_FRAME_CODES = re.compile(r"\033\[(?:H|2J|K|J)")

#: Where a mark may stand: at the row's start, or right after a status-line window name.
_MARK_PLACE = re.compile(r"(?:^|[ \[])\w*$")

_CODE_OF_NAME = {name: code for code, name in TMUX_COLOUR_NAMES.items()}

_TITLES = {
    12: "Totals round to the cent",
    13: "Prices show two decimals everywhere",
    14: "Cart shows an empty message",
}


@dataclass(frozen=True)
class _Span:
    """One coloured piece of a row: which window and row, its code, its text, its place."""

    window: str
    row: int
    code: str
    text: str
    before: str


_MERGED = {
    "pr": 21,
    "merge_commit": "d" * 40,
    "by": "dev-org",
    "rule": "green_complete_unprotected",
    "approved_by": None,
}

_FAILED = {
    "outcome": "failed",
    "reason": "pr_checks_failed",
    "duration_s": 420,
    "used": _USED,
    "kept": None,
    "next": "attempt 2 follows, 1 of 3 failed",
}


def _ended(issue: int, event_type: str, payload: dict[str, object]) -> LogRecord:
    """The record that ends #12 (merged) or #14 (failed)."""
    claimed = ("used",) if "used" in payload else ()
    return _win_rec(
        event_type,
        payload,
        issue=issue,
        attempt=1,
        when="2026-12-02T08:28:00Z",
        claimed=claimed,
        text="ended",
    )


def _fixture() -> list[LogRecord]:
    """#12 merged, #13 running as TMUX-E6 draws it, #14 failed."""
    done = [_picked(12, title=_TITLES[12]), _started(12), _ended(12, "pr.merged", _MERGED)]
    failed = [_picked(14, title=_TITLES[14]), _started(14), _ended(14, "delivery.finished", _FAILED)]
    return [*done, *_story13(), *failed]


def _own(records: list[LogRecord], issue: int) -> list[LogRecord]:
    """One issue's own records."""
    return [record for record in records if record.issue == issue]


def _status_line(records: list[LogRecord], *, color: bool) -> list[str]:
    """The status line over the three deliveries, at 80 columns."""
    marks = [windows.StatusWindow(name="status", current=True), windows.StatusWindow(name="loop")]
    marks.extend(
        windows.StatusWindow(name=str(issue), mark=issue_mark(_own(records, issue), read_at=READ_AT))
        for issue in _TITLES
    )
    return [windows.status_line("0 need you", marks, width=80, color=color)]


def _frame_rows(rows: list[str], *, color: bool) -> list[str]:
    """The rows as a pane shows them: drawn in place, the cursor codes taken off."""
    frame = windows.in_place_frame(rows, clear=True, color=color)
    return [_FRAME_CODES.sub("", row) for row in frame.split("\r\n")]


def _delivery(records: list[LogRecord], issue: int, *, color: bool) -> list[str]:
    """The delivery window of one issue, 80 columns by 20 rows."""
    drawn = windows.render_delivery_window(
        windows.DeliveryInput(records=records, issue=issue, width=80, height=20, read_at=READ_AT)
    )
    return _frame_rows(drawn, color=color)


def _overview(records: list[LogRecord], *, color: bool) -> list[str]:
    """Window 0 with every delivery listed by its mark, issue and title."""
    listed = [
        f"{issue_mark(_own(records, issue), read_at=READ_AT)} #{issue} {title}"
        for issue, title in _TITLES.items()
    ]
    lines = ["0 need you", "example/shop, read 09:31", "", f"RUNNING {len(listed)}", *listed]
    return _frame_rows(overview.render_overview(lines, height=12, read_at=READ_AT, width=80), color=color)


def _windows(*, color: bool) -> dict[str, list[str]]:
    """Every window drawn from the one fixture, by its name."""
    records = _fixture()
    drawn = {"status line": _status_line(records, color=color), "overview": _overview(records, color=color)}
    for issue in _TITLES:
        drawn[f"delivery #{issue}"] = _delivery(records, issue, color=color)
    return drawn


def _spans(window: str, number: int, row: str) -> tuple[list[_Span], str]:
    """The coloured pieces of one row, and the row with them taken out."""
    found: list[_Span] = []
    for pattern, as_code in ((_ANSI_SPAN, str), (_TMUX_SPAN, _CODE_OF_NAME.get)):
        for match in pattern.finditer(row):
            code = as_code(match[1]) or match[1]
            found.append(_Span(window, number, code, match[2], row[: match.start()]))
        row = pattern.sub("", row)
    return found, row


def _all_spans(drawn: dict[str, list[str]]) -> tuple[list[_Span], list[str]]:
    """Every coloured piece, and a complaint for each row with colour left over."""
    spans: list[_Span] = []
    left: list[str] = []
    for window, rows in drawn.items():
        for number, row in enumerate(rows, start=1):
            found, rest = _spans(window, number, row)
            spans.extend(found)
            if _ANY_COLOUR.search(rest):
                left.append(f"{window}, row {number}: colour outside a state: {row!r}")
    return spans, left


def _state_of(span: _Span) -> str | None:
    """The state a coloured piece stands for, when it is a mark or a state word at its place."""
    # A mark opens a pane row, or ends a window's name in the status line.
    if span.text in MARK_STATES and _MARK_PLACE.search(span.before):
        return MARK_STATES[span.text]
    if span.text in STATE_COLOURS and re.search(r"#\d+ $", span.before):
        return span.text
    return None


def test_only_a_mark_and_its_state_word_are_coloured() -> None:
    """With colour on, every escape holds a mark or a state word, in its state's colour."""
    spans, wrong = _all_spans(_windows(color=True))
    for span in spans:
        state = _state_of(span)
        if state is None or STATE_COLOURS[state] != span.code:
            wrong.append(f"{span.window}, row {span.row}: {span.text!r} is coloured {span.code}")
    assert not wrong, "\n".join(wrong)
    coloured = {span.window for span in spans}
    assert coloured == set(_windows(color=False)), f"windows with a coloured state: {sorted(coloured)}"


def test_a_state_has_one_colour_in_every_window() -> None:
    """Each state reads the same colour wherever it is drawn, and its word is coloured too."""
    codes: dict[str, set[str]] = defaultdict(set)
    places: dict[str, set[str]] = defaultdict(set)
    words: set[str] = set()
    for span in _all_spans(_windows(color=True))[0]:
        state = _state_of(span) or span.text
        codes[state].add(span.code)
        places[state].add(span.window)
        words.update({span.text} & set(STATE_COLOURS))
    assert {state: len(found) for state, found in codes.items()} == dict.fromkeys(codes, 1), dict(codes)
    assert {"done", "running", "failed"} <= words
    assert all(len(places[state]) >= 3 for state in ("done", "running", "failed")), dict(places)


def test_with_colour_off_no_window_holds_an_escape() -> None:
    """With colour off (NO_COLOR), the same windows hold no colour escape at all."""
    stray = [
        f"{window}, row {number}: {row!r}"
        for window, rows in _windows(color=False).items()
        for number, row in enumerate(rows, start=1)
        if _ANY_COLOUR.search(row)
    ]
    assert not stray, "\n".join(stray)
