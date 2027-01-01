"""A delivery window's header never shows a placeholder or a default (issue #6426).

TMUX-R15 fixes the eight header rows and their order. A value that cannot be
read shows as ``unknown`` in its place, and a true nothing as ``nothing yet``.
Each test draws the whole window from log records, as the view loop does, and
reads the header rows off the drawn lines.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

from dev_org.core.observe.log.log import LogRecord, make_record
from dev_org.core.observe.views.views.windows import DeliveryInput, render_delivery_window

_ISSUE = 13
_READ_AT = datetime(2026, 12, 2, 9, 40, tzinfo=timezone(timedelta(hours=1)))
_WIDTH = 80
_HEIGHT = 40
_PLACEHOLDERS = ("default", "none", "null", "n/a", "tbd", "?")


def _record(event_type: str, payload: dict[str, object], *, minute: int, text: str) -> LogRecord:
    return make_record(
        event_type,
        "example/shop",
        payload,
        occurred_at=f"2026-12-02T08:{minute:02d}:00Z",
        issue=_ISSUE,
        attempt=1,
        text=text,
    )


def _picked(title: str) -> LogRecord:
    payload: dict[str, object] = {"title": title, "priority": 1, "reason": "next on the board"}
    return _record("delivery.picked", payload, minute=1, text="picked")


def _started(**parts: str) -> LogRecord:
    """A start whose engine, model and node are the given text, empty when not named."""
    payload: dict[str, object] = {
        "engine": parts.get("engine", ""),
        "model": parts.get("model", ""),
        "node": parts.get("node", ""),
        "branch": f"devorg/{_ISSUE}-prices",
        "of": 3,
        "failures": 0,
        "ends_by": None,
        "kept": None,
        "engine_session": None,
    }
    return _record("delivery.started", payload, minute=2, text="attempt 1")


def _without(record: LogRecord, *keys: str) -> LogRecord:
    """The record as an older log line holds it, with ``keys`` left out entirely."""
    payload = {key: value for key, value in record.payload.items() if key not in keys}
    return replace(record, payload=payload)


def _header(records: list[LogRecord]) -> list[str]:
    """The eight header rows, as the window draws them at a roomy size."""
    lines = render_delivery_window(
        DeliveryInput(
            records=records,
            issue=_ISSUE,
            width=_WIDTH,
            height=_HEIGHT,
            read_at=_READ_AT,
            last_good_read_at=_READ_AT,
        )
    )
    return [line.rstrip() for line in lines[:8]]


def _no_placeholder(row: str) -> bool:
    words = [word.strip(",").lower() for word in row.split()]
    return not any(word in _PLACEHOLDERS for word in words)


def test_engine_row_names_each_missing_part_unknown() -> None:
    """Row 4 reads ``unknown`` for the engine, model and node the start left out."""
    started = _started(model="default", node="  ")
    row_four = _header([_picked("Show prices"), started])[3]
    assert row_four == "engine unknown, model unknown, node unknown"
    assert _no_placeholder(row_four)


def test_engine_row_reads_unknown_when_start_has_no_such_fields() -> None:
    """A start record without engine, model and node fields reads ``unknown`` for each."""
    started = _without(_started(), "engine", "model", "node")
    row_four = _header([_picked("Show prices"), started])[3]
    assert row_four == "engine unknown, model unknown, node unknown"


def test_engine_row_keeps_known_parts_beside_unknown_ones() -> None:
    """A start that names only its engine keeps it, and the rest read ``unknown``."""
    started = _started(engine="opencode")
    row_four = _header([_picked("Show prices"), started])[3]
    assert row_four == "opencode, model unknown, node unknown"


def test_title_and_attempt_rows_read_unknown_when_not_recorded() -> None:
    """With no title and no start recorded, rows 2 and 3 say ``unknown``."""
    rows = _header([_without(_picked(""), "title")])
    assert rows[1] == "title unknown"
    assert rows[2] == "attempt unknown"
    assert all(_no_placeholder(row) for row in rows[1:4])


def test_quiet_delivery_rows_read_nothing_yet_in_table_order() -> None:
    """A delivery with nothing reported or checked reads ``nothing yet`` in rows 5 and 6."""
    started = _started(engine="opencode", model="m", node="local")
    rows = _header([_picked("Show prices"), started])
    assert rows[0].split()[1] == f"#{_ISSUE}"
    assert rows[1] == "Show prices"
    assert rows[2].startswith("attempt 1, 0 of 3 failed")
    assert rows[3] == "opencode, m, local"
    assert rows[4] == "seen    nothing yet"
    assert rows[5] == "checked nothing yet"
    assert rows[6].startswith("next    ")
    assert rows[7].startswith("-- log ")
    assert all(row.strip() for row in rows)
