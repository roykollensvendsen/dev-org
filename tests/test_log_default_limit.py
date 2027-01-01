"""Without --since the log shows only its newest 200 events (LOG-R18, issue #6097).

The limit is counted on the events that match the question, before
neighbouring repeats fold into one line, and the page and ``--json`` keep
the same events in the same order. ``--since`` lifts the limit. These tests
fill a log of their own and read the ``dev-org log`` command's own output.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.observe.log.log import make_record
from dev_org.core.observe.views.views import log_view
from dev_org.service.journal.sinks import records
from dev_org.service.journal.sinks.records import log_store

if TYPE_CHECKING:
    from pathlib import Path

#: The moment of the oldest event; each later event comes one minute after.
FIRST = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
TOTAL = 250
IDLE = {"reason": "nothing_ready", "waiting": [], "held_by": [], "running": [], "repeat": False}
FOLDED_TEXT = "nothing to do"
_NUMBERED = re.compile(r"\bevent (\d{3})\b")


@pytest.fixture(autouse=True)
def _own_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test reads and writes a log of its own, at a fixed width."""
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setenv("COLUMNS", "100")
    monkeypatch.setattr(records, "durable_event_sink", lambda: None)


def _moment(number: int) -> str:
    return (FIRST + timedelta(minutes=number)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fill(*, folded_from: int = TOTAL) -> None:
    """Write 250 idle events; from ``folded_from`` on they share their words and fold."""
    store = log_store()
    for number in range(TOTAL):
        text = FOLDED_TEXT if number >= folded_from else f"event {number:03d}"
        store.append(make_record("loop.idle", "example/shop", IDLE, occurred_at=_moment(number), text=text))


def _run(capsys: pytest.CaptureFixture[str], *line: str) -> list[str]:
    assert cli.main(["log", *line]) == 0
    return capsys.readouterr().out.splitlines()


def _numbers(lines: list[str]) -> list[int]:
    """The numbers of the events the page shows on their own line, in page order."""
    found = (_NUMBERED.search(line) for line in lines)
    return [int(match.group(1)) for match in found if match]


def test_the_page_and_json_show_the_same_newest_200_oldest_first(capsys: pytest.CaptureFixture[str]) -> None:
    """Criterion 1: of 250 events, both forms show numbers 50 to 249 in that order."""
    _fill()
    page = _run(capsys)
    assert log_view.OLDER_HIDDEN_LINE in page
    assert _numbers(page) == list(range(TOTAL - log_view.VIEW_LIMIT, TOTAL))
    shown = [json.loads(line) for line in _run(capsys, "--json")]
    assert [row["text"] for row in shown] == [f"event {n:03d}" for n in _numbers(page)]
    assert [row["occurred_at"] for row in shown] == [_moment(n) for n in _numbers(page)]


def test_the_limit_is_counted_before_repeats_fold(capsys: pytest.CaptureFixture[str]) -> None:
    """Criterion 2: the newest 100 fold into one line, and still only 200 events are shown."""
    folded_from = TOTAL - 100
    _fill(folded_from=folded_from)
    page = _run(capsys)
    assert _numbers(page) == list(range(TOTAL - log_view.VIEW_LIMIT, folded_from))
    folds = [line for line in page if FOLDED_TEXT in line]
    assert len(folds) == 1
    assert folds[0].endswith(f"again at {_page_clock(TOTAL - 1)}")
    shown = [json.loads(line) for line in _run(capsys, "--json")]
    assert len(shown) == log_view.VIEW_LIMIT
    assert shown[0]["text"] == f"event {TOTAL - log_view.VIEW_LIMIT:03d}"


def _page_clock(number: int) -> str:
    """The clock time the page prints for one event, in this machine's zone."""
    return f"{(FIRST + timedelta(minutes=number)).astimezone():%H:%M:%S}"


def test_since_before_the_oldest_event_shows_all_250(capsys: pytest.CaptureFixture[str]) -> None:
    """Criterion 3: --since from the day before lifts the limit, in both forms."""
    _fill()
    page = _run(capsys, "--since", "2026-11-30")
    assert log_view.OLDER_HIDDEN_LINE not in page
    assert _numbers(page) == list(range(TOTAL))
    assert len(_run(capsys, "--since", "2026-11-30", "--json")) == TOTAL
