"""A log text longer than its column goes on below it, whole and lined up (issue #6651).

LOG-R15 loses no text to the width: what does not fit wraps at a space and
goes on at the text column, and a word longer than the room is broken at the
edge. Each test draws one event through the page itself, at 80 columns and
in the narrow form of 40.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from dev_org.core.observe.log.log import make_record
from dev_org.core.observe.views.views.log_view import LogView, render

#: The page's width, and the column its text starts at (LOG-R10, LOG-R11).
FORMS = [pytest.param(80, 30, id="80"), pytest.param(40, 2, id="40")]

#: The first three columns of the event drawn here: time, issue and word.
COLUMNS = "08:00:00  #42  said         "

#: Numbered words, so a lost, doubled or swapped one cannot pass unseen.
WORDS = [f"{'word' * (number % 4 + 1)}{number}" for number in range(40)]

#: One word longer than the text column of either form.
LONG_WORD = "/".join(f"part{number}" for number in range(30))


def _text_rows(text: str, width: int) -> tuple[str, list[str]]:
    """The event's first three columns, and the rows its text stands in."""
    record = make_record(
        "operator.said",
        "example/shop",
        {"text": None, "session": None},
        issue=42,
        occurred_at="2026-12-02T08:00:00Z",
        text=text,
    )
    read_at = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
    page = render([record], LogView(project="example/shop", read_at=read_at, narrow=width == 40))
    first = next(index for index, line in enumerate(page) if line.startswith("08:00:00"))
    if width == 40:
        return page[first], page[first + 1 :]
    head = page[first][: len(COLUMNS)]
    return head, [" " * len(head) + page[first][len(head) :], *page[first + 1 :]]


@pytest.mark.parametrize(("width", "column"), FORMS)
def test_every_word_of_a_long_text_is_drawn_in_order(width: int, column: int) -> None:
    """The rows read back as the event's own words, none lost and none moved."""
    _, rows = _text_rows(" ".join(WORDS), width)
    assert len(rows) > 1, rows
    assert " ".join(row[column:] for row in rows).split() == WORDS


@pytest.mark.parametrize(("width", "column"), FORMS)
def test_the_rest_of_a_long_text_stays_inside_the_width_and_lined_up(width: int, column: int) -> None:
    """Each row starts at the text column, leaves the others empty, and fits."""
    head, rows = _text_rows(" ".join(WORDS), width)
    assert head.rstrip() == COLUMNS.rstrip()
    assert [len(row) - len(row.lstrip()) for row in rows] == [column] * len(rows), rows
    assert max(len(row) for row in rows) <= width, rows


@pytest.mark.parametrize(("width", "column"), FORMS)
def test_a_word_longer_than_its_column_is_broken_and_never_cut(width: int, column: int) -> None:
    """A word with no space to wrap at fills row after row, every letter kept."""
    _, rows = _text_rows(LONG_WORD, width)
    assert "".join(row[column:] for row in rows) == LONG_WORD
    assert max(len(row) for row in rows) <= width, rows
