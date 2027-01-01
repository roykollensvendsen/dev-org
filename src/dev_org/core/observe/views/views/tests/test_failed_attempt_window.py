"""A failed attempt's window says why it failed and what dev-org does next (issue #6404).

The operator reads this window to decide whether to step in. Each test draws
the whole window from log records, as the view loop does, and reads the
`next` row and the needs block off the drawn rows (TMUX-R17 to TMUX-R19).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from dev_org.core.observe.log.log import LogRecord, make_record
from dev_org.core.observe.views.views.windows import DeliveryInput, render_delivery_window

_ISSUE = 13
_READ_AT = datetime(2026, 12, 2, 9, 40, tzinfo=timezone(timedelta(hours=1)))
_CAUSE = "local checks failed: 2 tests are red"
_WIDTH = 80
_HEIGHT = 40
_LOG_ROW = re.compile(r"^\d\d:\d\d:\d\d ")
_UNUSED = {"engine_s": None, "tokens": None, "money": None}


def _record(
    event_type: str, payload: dict[str, object], *, attempt: int, minute: int, text: str
) -> LogRecord:
    when = f"2026-12-02T08:{minute:02d}:00Z"
    claimed = ("used",) if "used" in payload else ()
    return make_record(
        event_type,
        "example/shop",
        payload,
        occurred_at=when,
        issue=_ISSUE,
        attempt=attempt,
        text=text,
        claimed=claimed,
    )


def _attempt(attempt: int, failures: int) -> list[LogRecord]:
    """One attempt that started with ``failures`` behind it and ended FAILED for the same cause."""
    started = _record(
        "delivery.started",
        {
            "engine": "opencode",
            "model": "m",
            "node": "local",
            "branch": f"devorg/{_ISSUE}-prices",
            "of": 3,
            "failures": failures,
            "ends_by": f"2026-12-02T09:{attempt * 5:02d}:00Z",
            "kept": None,
            "engine_session": None,
        },
        attempt=attempt,
        minute=attempt * 5,
        text=f"attempt {attempt}: opencode, m, local",
    )
    finished = _record(
        "delivery.finished",
        # The loop leaves ``next`` empty, so the window works out the next step itself.
        {
            "outcome": "failed",
            "reason": "checks_failed",
            "duration_s": 180,
            "used": _UNUSED,
            "kept": None,
            "next": None,
        },
        attempt=attempt,
        minute=attempt * 5 + 3,
        text=f"attempt {attempt} after 3m: {_CAUSE}",
    )
    return [started, finished]


def _window(attempts: int) -> list[str]:
    picked = _record(
        "delivery.picked",
        {"title": "Prices", "priority": 2, "reason": "highest_priority"},
        attempt=1,
        minute=1,
        text="Prices",
    )
    records = [picked]
    for attempt in range(1, attempts + 1):
        records += _attempt(attempt, attempt - 1)
    rows = render_delivery_window(
        DeliveryInput(records=records, issue=_ISSUE, width=_WIDTH, height=_HEIGHT, read_at=_READ_AT)
    )
    return [row.rstrip() for row in rows]


def _next_value(rows: list[str]) -> str:
    return next(row for row in rows if row.startswith("next")).removeprefix("next").strip()


def _needs_block(rows: list[str], bar: str) -> list[str]:
    """The rows from the needs bar to the end of the window."""
    start = next(index for index, row in enumerate(rows) if row.startswith(bar))
    return rows[start:]


def _below_bar(rows: list[str], bar: str) -> str:
    return " ".join(_needs_block(rows, bar)[1:])


def test_a_failed_attempt_with_tries_left_names_its_cause_and_the_retry() -> None:
    rows = _window(1)
    assert _next_value(rows) == "attempt 2 follows, 1 of 3 failed"
    assert f"Attempt 1 failed: {_CAUSE}." in _below_bar(rows, f"-- #{_ISSUE} needs nothing from you")


def test_the_last_try_used_shows_the_set_aside_end_and_no_step_for_the_operator() -> None:
    rows = _window(3)
    value = _next_value(rows)
    assert value == "set aside: nothing more starts"
    assert "you" not in value.split()
    assert f"3 of 3 attempts failed. Attempt 3 failed: {_CAUSE}." in _below_bar(
        rows, f"-- #{_ISSUE} needs you: it stopped"
    )


def test_the_needs_block_is_drawn_last_in_both_cases() -> None:
    for attempts, bar in ((1, "needs nothing from you"), (3, "needs you: it stopped")):
        rows = _window(attempts)
        block = _needs_block(rows, f"-- #{_ISSUE} {bar}")
        assert len(rows) == _HEIGHT
        assert rows[-1].strip(), "the needs block ends on the pane's last row"
        assert not any(_LOG_ROW.match(row) or row.startswith(("--", "next")) for row in block[1:])
        assert "failed" in " ".join(block[1:])
