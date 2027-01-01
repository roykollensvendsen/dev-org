"""Repeated waits for a place fold into one line that shows time (issue #6634).

LOG-R17 folds repeats into one line, and the fold shows time, never a count
of looks: how often the loop looked says nothing about how long the issue
waited. These tests draw ``loop.no_place`` waits through the page itself.
"""

from __future__ import annotations

import dataclasses
import re
from datetime import UTC, datetime, timedelta

import pytest

from dev_org.core.observe.log.log import LogRecord, make_record
from dev_org.core.observe.views.views.log_view import LogView, render

READ_AT = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
START = datetime(2026, 12, 2, 8, 0, tzinfo=UTC)
WAIT_TEXT = "memory is short, 1 of 4 places free"


def _wait(minute: float) -> LogRecord:
    """One ``loop.no_place`` wait of issue #42, ``minute`` minutes after the start."""
    base = make_record(
        "loop.resumed",
        "example/shop",
        {"paused_s": 1, "by": "owner"},
        occurred_at=(START + timedelta(minutes=minute)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        text=WAIT_TEXT,
    )
    payload = {"resource": "memory", "free": 1, "places": 4, "running": 3}
    return dataclasses.replace(base, event_type="loop.no_place", issue=42, payload=payload)


def _other(minute: float) -> LogRecord:
    """A different event between the waits: the loop resumed."""
    return make_record(
        "loop.resumed",
        "example/shop",
        {"paused_s": 60, "by": "owner"},
        occurred_at=(START + timedelta(minutes=minute)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        text="after 1m 00s",
    )


def _page(records: list[LogRecord], *, narrow: bool = False) -> list[str]:
    """The page's lines after its day line."""
    page = render(records, LogView(project="example/shop", read_at=READ_AT, narrow=narrow))
    day = next(index for index, line in enumerate(page) if line.startswith("-- "))
    return page[day + 1 :]


def _events(records: list[LogRecord]) -> list[str]:
    """Each event at 80 columns as one string: its first line and the wrapped text after it."""
    events: list[str] = []
    for line in _page(records):
        if line[:1].isdigit():
            events.append(line)
        else:
            events[-1] += f" {line.strip()}"
    return events


FIVE_OVER_TWELVE = [0, 3, 6, 9, 12]


def test_five_waits_over_12_minutes_fold_into_one_line_naming_the_span() -> None:
    """Five identical waits become one line ending ``for 12 min``, with no count of looks."""
    lines = _events([_wait(m) for m in FIVE_OVER_TWELVE])
    assert len(lines) == 1, lines
    assert lines[0].startswith("08:00:00"), lines
    assert lines[0].endswith("; for 12 min"), lines
    assert not re.search(r"\b5\b|\btimes\b|\blooks?\b|x5", lines[0]), lines


def test_a_different_event_between_waits_breaks_the_fold() -> None:
    """Two folds stand with the other event between them, each naming its own span."""
    records = [_wait(0), _wait(4), _other(5), _wait(6), _wait(13)]
    lines = _events(records)
    assert len(lines) == 3, lines
    assert lines[0].endswith("; for 4 min"), lines
    assert lines[1].endswith("after 1m 00s"), lines
    assert lines[2].startswith("08:06:00"), lines
    assert lines[2].endswith("; for 7 min"), lines


@pytest.mark.parametrize(("form", "width"), [("standard", 80), ("narrow", 40)])
def test_the_folded_line_fits_80_columns_and_40_in_the_narrow_form(form: str, width: int) -> None:
    """Every line of the fold stays within its form's width, and keeps the span (LOG-R10, LOG-R11)."""
    lines = _page([_wait(m) for m in FIVE_OVER_TWELVE], narrow=form == "narrow")
    assert all(len(line) <= width for line in lines), lines
    assert " ".join(line.strip() for line in lines).endswith("for 12 min"), lines
