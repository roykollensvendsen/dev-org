"""The truth bar says whether the log was read just now, too long ago, or not at all (TMUX-R12).

Every tmux view has a bar under its header, ``-- log <state>, read HH:MM:SS
<zone>``, filled with ``-`` to the width. The state is ``ok``; ``stale`` once
the last good read is more than 15 seconds old; ``unreachable`` after a failed
read. The log window's live line names the same state. Every test runs on a
fixed clock, and the bar is read off the delivery window as the view draws it.
"""

from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

import pytest

from dev_org.core.observe.log.log import FileLogStore, LogRecord, make_record
from dev_org.core.observe.views.views.text import display_width
from dev_org.core.observe.views.views.windows import DeliveryInput, render_delivery_window
from dev_org.entries.commands.log.log_follow import FollowSettings, follow_view

if TYPE_CHECKING:
    from pathlib import Path

_ISSUE = 13
_READ_AT = datetime(2026, 12, 2, 9, 40, 0, tzinfo=timezone(timedelta(hours=1), "CET"))
_TRUTH_ROW = 7  # the eighth header row, counted from zero


def _started() -> list[LogRecord]:
    """A delivery that was picked and started, so its window opens."""
    payload: dict[str, object] = {"title": "Prices show two decimals", "priority": 1, "reason": "next"}
    picked = make_record(
        "delivery.picked",
        "example/shop",
        payload,
        occurred_at="2026-12-02T08:30:00Z",
        issue=_ISSUE,
        text="picked",
    )
    start: dict[str, object] = {
        "engine": "claude",
        "model": "opus",
        "node": "hub",
        "branch": "devorg/13-prices",
        "of": 3,
        "failures": 0,
        "ends_by": None,
        "kept": None,
        "engine_session": None,
    }
    started = make_record(
        "delivery.started",
        "example/shop",
        start,
        occurred_at="2026-12-02T08:31:00Z",
        issue=_ISSUE,
        attempt=1,
        text="attempt 1",
    )
    return [picked, started]


def _bar(*, width: int = 80, age_s: float = 0.0, read_failed: bool = False) -> str:
    """The truth bar of the delivery window, drawn at ``_READ_AT`` with a read ``age_s`` old."""
    lines = render_delivery_window(
        DeliveryInput(
            records=_started(),
            issue=_ISSUE,
            width=width,
            height=40,
            read_at=_READ_AT,
            last_good_read_at=_READ_AT - timedelta(seconds=age_s),
            read_failed=read_failed,
            failed_since=_READ_AT if read_failed else None,
        )
    )
    return lines[_TRUTH_ROW]


def test_the_bar_says_ok_stale_or_unreachable_on_a_fixed_clock() -> None:
    """TMUX-R12: 5 s old reads ``ok``, 16 s old reads ``stale``, a failed read ``unreachable``."""
    assert _bar(age_s=5).startswith("-- log ok, read 09:39:55 CET ")
    assert _bar(age_s=16).startswith("-- log stale, read 09:39:44 CET ")
    assert _bar(age_s=3, read_failed=True).startswith("-- log unreachable, read 09:39:57 CET ")


@pytest.mark.parametrize("width", [40, 80, 120])
def test_the_bar_is_filled_with_dashes_to_the_window_width(width: int) -> None:
    """TMUX-R12: the bar ends in ``-`` exactly at the window's last column."""
    bar = _bar(width=width, age_s=5)
    words = "-- log ok, read 09:39:55 CET"
    assert display_width(bar) == width
    assert bar == words + " " + "-" * (width - len(words) - 1)


def _follow(place: Path, *, lose_the_log: bool) -> None:
    """Run the log window's follow for two polls on the fixed clock, on a terminal."""
    place.mkdir()
    store = FileLogStore(place)
    for record in _started():
        store.append(record)
    polls = [0]

    def sleep(_seconds: float) -> None:
        polls[0] += 1
        if lose_the_log and polls[0] == 1:
            (place / "events.jsonl").write_text("bad{{\n", encoding="utf-8")
        if polls[0] > 2:
            raise KeyboardInterrupt

    settings = FollowSettings(
        issue=None,
        since=None,
        project="example/shop",
        read_at=_READ_AT,
        narrow=False,
        color=False,
        utf8=True,
        clock=lambda: _READ_AT,
        sleep=sleep,
        terminal=True,
    )
    # Ctrl-C with the log readable is raised again, for the command line to end with 130.
    with contextlib.suppress(KeyboardInterrupt):
        follow_view(store, store.read_all(), settings)


def test_the_live_line_names_the_same_state_as_the_bar(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """TMUX-R12, LOG-R19: window 1's live line ends in the state the truth bar says."""
    _follow(tmp_path / "good", lose_the_log=False)
    good = capsys.readouterr().out
    assert "now 09:40:00, 0 need you, log ok" in good
    assert _bar(age_s=0).startswith("-- log ok,")

    _follow(tmp_path / "down", lose_the_log=True)
    down = capsys.readouterr().out
    assert "now 09:40:00, LOG DOWN, retrying, log unreachable" in down
    assert _bar(read_failed=True).startswith("-- log unreachable,")
