"""A row too long for its width keeps every word of its text (issue #6651).

LOG-R15 says no text is lost to the width. These tests draw one event whose
text is longer than its column, at 80 columns and in the 40-column narrow
form, and read the words back from the drawn rows in order. The rows that
carry the rest of the text stay inside the width, under the text column.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from dev_org.core.log import make_record
from dev_org.core.views.log_view import (
    GAP,
    ISSUE_MIN_WIDTH,
    NARROW_INDENT,
    NARROW_WIDTH,
    STANDARD_WIDTH,
    TIME_WIDTH,
    WORD_WIDTH,
    LogView,
    render,
)

#: Forty distinct words, so a lost or repeated word shows in the order.
WORDS = [f"word{number:02d}-{'x' * (number % 5)}" for number in range(1, 41)]
LONG_TEXT = " ".join(WORDS)

ISSUE = 651
ISSUE_WIDTH = max(ISSUE_MIN_WIDTH, len(f"#{ISSUE}"))
WORD = "said"
READ_AT = datetime(2027, 1, 1, 9, 0, tzinfo=UTC)

#: Where the text column starts at 80: time, issue and word, two spaces apart.
TEXT_COLUMN = TIME_WIDTH + len(GAP) + ISSUE_WIDTH + len(GAP) + WORD_WIDTH + len(GAP)


def _rows(*, narrow: bool) -> list[str]:
    """The rows one long ``said`` event draws, without the opening and day lines."""
    record = make_record(
        "operator.said",
        "example/shop",
        {"text": LONG_TEXT, "session": "s-1"},
        issue=ISSUE,
        source="dev-org",
        occurred_at="2027-01-01T08:00:00Z",
        text=LONG_TEXT,
    )
    page = render([record], LogView(project="example/shop", read_at=READ_AT, narrow=narrow))
    day = next(index for index, line in enumerate(page) if line.startswith("-- "))
    return page[day + 1 :]


def _shown_words(rows: list[str], *, narrow: bool) -> list[str]:
    """The text's words as the rows show them, first row to last."""
    text_rows = rows[1:] if narrow else [rows[0][TEXT_COLUMN:], *rows[1:]]
    return " ".join(text_rows).split()


#: The two widths the page is drawn at: the standard form and the narrow one.
WIDTHS = [STANDARD_WIDTH, NARROW_WIDTH]


@pytest.mark.parametrize("width", WIDTHS)
def test_a_text_longer_than_its_column_keeps_every_word_in_order(width: int) -> None:
    """Every word of the text is drawn, once each, in the order it was written."""
    narrow = width == NARROW_WIDTH
    rows = _rows(narrow=narrow)
    assert len(rows) > (2 if narrow else 1), rows
    assert _shown_words(rows, narrow=narrow) == WORDS, rows


@pytest.mark.parametrize("width", WIDTHS)
def test_the_rows_that_carry_the_rest_stay_inside_the_width_and_lined_up(width: int) -> None:
    """The first row holds the four columns; every later row starts under the text."""
    narrow = width == NARROW_WIDTH
    rows = _rows(narrow=narrow)
    indent = NARROW_INDENT if narrow else " " * TEXT_COLUMN
    word_column = TIME_WIDTH + len(GAP) + ISSUE_WIDTH + len(GAP)
    assert all(len(row) <= width for row in rows), rows
    assert rows[0][TIME_WIDTH:word_column] == f"{GAP}#{ISSUE}{GAP}", rows
    assert rows[0][word_column:].startswith(WORD), rows
    if not narrow:
        assert rows[0][TEXT_COLUMN - len(GAP) : TEXT_COLUMN] == GAP, rows
    for row in rows[1:]:
        assert row.startswith(indent), rows
        assert row[len(indent)] != " ", rows
