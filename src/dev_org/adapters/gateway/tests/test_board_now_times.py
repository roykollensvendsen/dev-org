"""The board's ``Now`` field gives times, never ages (BOARD-R19, issue #6341).

A time today reads ``09:21`` and one from another day ``1 Dec 16:40``, in
the clock's own zone. When the day changes, the first look dates every
bare time the board still holds from the day before, so a card written
yesterday never reads as if it were today's.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from dev_org.adapters.gateway.board_dir import BoardDirAdapter
from dev_org.adapters.gateway.clock import CLOCK_ENV, Clock
from dev_org.adapters.gateway.tests.test_seams import seam
from dev_org.model.board.board_states import IssueFacts, now_of, redated
from dev_org.service.board import look_wiring
from dev_org.service.delivery import delivery_wiring
from dev_org.service.loop.loop_control import start as loop_start

if TYPE_CHECKING:
    import types

    import pytest

__all__ = ["seam"]

OSLO = ZoneInfo("Europe/Oslo")
NOW = datetime(2026, 12, 31, 9, 31, tzinfo=OSLO)

#: An age such as ``5m ago`` or ``2 hours ago``, which no line may hold.
AGE = re.compile(r"\bago\b|\b\d+\s*[smhd]\b")


def _running(started_at: datetime) -> IssueFacts:
    """A running attempt started at ``started_at``, alive just now."""
    return IssueFacts(number="13", attempt_under_way=True, last_life=NOW, started_at=started_at)


def _card_now(seam: types.SimpleNamespace, number: int) -> str:
    """The ``Now`` line the board folder holds for one issue."""
    project = json.loads((seam.board_dir / "project.json").read_text(encoding="utf-8"))
    return next(str(card["now"]) for card in project["cards"] if card["number"] == number)


def _look(seam: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch, at: str) -> None:
    """One seamed look at the fake clock's time ``at``."""
    monkeypatch.setenv(CLOCK_ENV, at)
    args = argparse.Namespace(once=True, dry_run=False, workspace=str(seam.repo))
    run = delivery_wiring.deliver_issue
    assert loop_start.start_once(args, look_wiring.ATTEMPT_PARTS, lambda: None, run) == 0


def test_a_line_gives_a_time_today_and_a_dated_time_for_another_day() -> None:
    """AC1: ``HH:MM`` for today, ``<d> <Mon> HH:MM`` for another day, and never an age."""
    today = now_of(_running(NOW - timedelta(minutes=10)), "running", now=NOW)
    earlier = now_of(_running(datetime(2026, 12, 1, 16, 40, tzinfo=OSLO)), "running", now=NOW)
    written_today = redated("● running since 09:21, attempt 1", NOW, now=NOW)
    in_utc = now_of(_running(datetime(2026, 12, 31, 8, 21, tzinfo=ZoneInfo("UTC"))), "running", now=NOW)

    assert today == written_today == in_utc == "● running since 09:21, attempt 1"
    assert earlier == "● running since 1 Dec 16:40, attempt 1"
    assert not any(AGE.search(line) for line in (today, earlier, in_utc))


def test_a_bare_time_from_yesterday_gains_its_day() -> None:
    """AC2: a bare time written before midnight reads with its day after it, and stays in 38 characters."""
    written = datetime(2026, 12, 30, 23, 50, tzinfo=OSLO)
    after_midnight = datetime(2026, 12, 31, 0, 5, tzinfo=OSLO)

    assert redated("✓ done: PR #22 merged at 23:50", written, now=after_midnight) == (
        "✓ done: PR #22 merged at 30 Dec 23:50"
    )
    assert redated("● running since 23:50, attempt 1", written, now=after_midnight) == (
        "● running since 30 Dec 23:50, attempt…"
    )
    dated = "✗ failed at 1 Dec 16:40: no change"
    assert redated(dated, written, now=after_midnight) == dated


def test_the_folder_board_dates_only_what_an_earlier_day_wrote(seam: types.SimpleNamespace) -> None:
    """AC2: the folder board rewrites a card written yesterday and leaves today's card alone."""
    yesterday = BoardDirAdapter(seam.board_dir, Clock({CLOCK_ENV: "2026-12-30T23:50:00+01:00"}))
    yesterday.write_card(11, "Done", "✓ done: PR #22 merged at 23:50")
    today = BoardDirAdapter(seam.board_dir, Clock({CLOCK_ENV: "2026-12-31T00:01:00+01:00"}))
    today.write_card(12, "Done", "✓ done: PR #23 merged at 00:01")

    changed = today.redate_now_lines(datetime(2026, 12, 31, 0, 5, tzinfo=OSLO))

    assert changed == [11]
    assert _card_now(seam, 11) == "✓ done: PR #22 merged at 30 Dec 23:50"
    assert _card_now(seam, 12) == "✓ done: PR #23 merged at 00:01"
    assert today.redate_now_lines(datetime(2026, 12, 31, 0, 6, tzinfo=OSLO)) == []


def test_the_first_look_after_midnight_dates_yesterdays_running_card(
    seam: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: a look before midnight writes a bare time; the first look after it adds the day.

    The story's engine script ends #11's attempt with steps dated that morning,
    so they are all due at the look after midnight, the attempt finishes and
    its card moves to Checking. An engine script with no step for #11 keeps the
    attempt running for its whole 30 minutes, past the look at 00:00:30, so
    the card the second look sees is still the one written at 23:50.
    """
    header = json.dumps({"schema": "dev-org.engine-script.v1"})
    (seam.engine_dir / "script.jsonl").write_text(header + "\n", encoding="utf-8")
    _look(seam, monkeypatch, "2026-12-02T23:50:05+01:00")
    assert _card_now(seam, 11) == "● running since 23:50, attempt 1"

    _look(seam, monkeypatch, "2026-12-03T00:00:30+01:00")

    assert _card_now(seam, 11) == "● running since 2 Dec 23:50, attempt 1"
