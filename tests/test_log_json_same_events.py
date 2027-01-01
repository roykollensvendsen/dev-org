"""``dev-org log --json`` names the same events in the same order as the page (LOG-R21, issue #6633).

A script that reads the JSON lines must read the same story the operator
sees on the plain page (BOX-R5). These tests fill a log of their own with
twelve events of mixed kinds, read both forms of the ``dev-org log``
command, and compare them event by event: with no question, with
``--since``, and with an issue. The operator's own log is never read
(LOG-R9).
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast

import _log_guard
import pytest

from dev_org import cli
from dev_org.core.observe.log.log import make_record, operator_place
from dev_org.core.observe.log.log_catalogue import EVENT_CATALOGUE
from dev_org.service.journal.sinks import records
from dev_org.service.journal.sinks.records import log_store

if TYPE_CHECKING:
    from pathlib import Path

#: The moment of the oldest event; each later event comes ten minutes after.
FIRST = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)

#: The fixture: one kind and one issue (or none) per event, oldest first.
EVENTS: tuple[tuple[str, int | None], ...] = (
    ("loop.started", None),
    ("delivery.picked", 41),
    ("delivery.started", 41),
    ("work.committed", 41),
    ("loop.idle", None),
    ("delivery.picked", 42),
    ("pr.opened", 41),
    ("pr.checks", 41),
    ("operator.said", 42),
    ("pr.merged", 41),
    ("issue.closed", 41),
    ("loop.stopped", None),
)

_NUMBERED = re.compile(r"\bevent (\d{2})\b")


@pytest.fixture(autouse=True)
def _own_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test reads and writes a log of its own, at a fixed width."""
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setenv("COLUMNS", "100")
    monkeypatch.setattr(records, "durable_event_sink", lambda: None)


def _moment(number: int) -> str:
    return (FIRST + timedelta(minutes=10 * number)).strftime("%Y-%m-%dT%H:%M:%SZ")


#: The fields whose unknown value the store refuses, given a value it reads.
KNOWN = {"used": {"engine_s": 75, "tokens": 1200, "money": None}}


def _payload(event_type: str) -> dict[str, object]:
    """Every field the catalogue requires for the kind, unknown unless the store needs a value."""
    fields = cast("list[str]", EVENT_CATALOGUE[event_type]["required_payload"])
    return {field: KNOWN.get(field) for field in fields}


def _fill() -> None:
    """Write the twelve events of the fixture, each with its own words."""
    store = log_store()
    for number, (event_type, issue) in enumerate(EVENTS):
        payload = _payload(event_type)
        record = make_record(
            event_type,
            "example/shop",
            payload,
            issue=issue,
            claimed=[field for field in KNOWN if field in payload],
            occurred_at=_moment(number),
            text=f"event {number:02d}",
        )
        store.append(record)


def _run(capsys: pytest.CaptureFixture[str], *line: str) -> list[str]:
    assert cli.main(["log", *line]) == 0
    return capsys.readouterr().out.splitlines()


def _page_numbers(lines: list[str]) -> list[int]:
    """The numbers of the events the plain page shows, in page order."""
    found = (_NUMBERED.search(line) for line in lines)
    return [int(match.group(1)) for match in found if match]


def _json_numbers(lines: list[str]) -> list[int]:
    """The numbers of the events the JSON lines name, checking each is one event object."""
    rows = [json.loads(line) for line in lines]
    assert {row["schema"] for row in rows} <= {"dev-org.event.v1"}
    return [int(_NUMBERED.fullmatch(row["text"]).group(1)) for row in rows]  # type: ignore[union-attr]


def _both(capsys: pytest.CaptureFixture[str], *line: str) -> tuple[list[int], list[int]]:
    """The events the plain page and the JSON lines name for one question."""
    return _page_numbers(_run(capsys, *line)), _json_numbers(_run(capsys, *line, "--json"))


def test_json_names_every_event_of_the_page_in_page_order(capsys: pytest.CaptureFixture[str]) -> None:
    """Criterion 1: twelve mixed events, one event object per event on the page, same order."""
    _fill()
    page, rows = _both(capsys)
    assert page == list(range(len(EVENTS)))
    assert rows == page
    kinds = [json.loads(line)["event_type"] for line in _run(capsys, "--json")]
    assert kinds == [kind for kind, _issue in EVENTS]


def test_since_keeps_both_views_on_the_same_events(capsys: pytest.CaptureFixture[str]) -> None:
    """Criterion 2: from the sixth event on, both forms name events 5 to 11 in order."""
    _fill()
    page, rows = _both(capsys, "--since", _moment(5))
    assert page == list(range(5, len(EVENTS)))
    assert rows == page


def test_an_issue_keeps_both_views_on_the_same_events(capsys: pytest.CaptureFixture[str]) -> None:
    """Criterion 2: the events of issue 41 only, the same in both forms."""
    _fill()
    page, rows = _both(capsys, "41")
    assert page == [number for number, (_kind, issue) in enumerate(EVENTS) if issue == 41]
    assert rows == page


def test_an_issue_and_since_together_keep_both_views_the_same(capsys: pytest.CaptureFixture[str]) -> None:
    """Criterion 2: issue 41 from the sixth event on, the same in both forms."""
    _fill()
    page, rows = _both(capsys, "41", "--since", _moment(5))
    assert page == [6, 7, 9, 10]
    assert rows == page


def test_the_comparison_never_touches_the_operator_s_log(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 3: the store lives in the test's own folder and the operator's log is unchanged."""
    before = _log_guard.snapshot(operator_place())
    _fill()
    assert log_store().store_path.is_relative_to(tmp_path)
    _both(capsys)
    _both(capsys, "41", "--since", _moment(5))
    assert _log_guard.changed(operator_place(), before) == []
