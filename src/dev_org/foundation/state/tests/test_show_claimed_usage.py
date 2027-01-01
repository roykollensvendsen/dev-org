"""``dev-org show`` and ``--json`` name the same claimed figures (issue #5493, DEL-R43).

An attempt that wrote no ``session.usage`` record still has the figures its
end report claimed. The text and the ``dev-org.issue.v1`` object read one
reading of them, so neither shows a figure the other leaves out. The board
and the log are stand-ins; the reading and the writing are the command's own.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.entries.commands import show as show_command
from dev_org.entries.commands.status import show_gather
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    import pytest

_START = datetime(2026, 12, 2, 8, 0, tzinfo=UTC)

#: What one finished delivery's end report claimed it used.
_USED = {"engine_s": 720, "tokens": 41_000, "money": {"amount": "0.12", "currency": "USD"}}


def _store(event_type: str, payload: dict[str, object]) -> InMemoryStore:
    """Issue 13 with one finished attempt holding a single record."""
    store = InMemoryStore()
    store.save_task(Task(id="t-GH-13", organization_id="o-1", project_id="p-1", title="Prices"))
    ended = _START + timedelta(minutes=30)
    store.save_attempt(
        Attempt(id="a-1", task_id="t-GH-13", status="completed", started_at=_START, ended_at=ended)
    )
    store.append_event(
        Event(
            id="ev-1",
            event_type=event_type,
            organization_id="o-1",
            project_id="p-1",
            task_id="t-GH-13",
            attempt_id="a-1",
            source="dev-org",
            occurred_at=ended,
            recorded_at=ended,
            payload=payload,
        )
    )
    return store


def _hold(monkeypatch: pytest.MonkeyPatch, store: InMemoryStore) -> None:
    """The board knows issue 13 and the log is ``store``."""
    issue = BoardIssue(external_id="13", title="Prices", labels=frozenset({"type:slice"}))
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.setattr(show_gather, "_issue", lambda _repo, _number: issue)
    monkeypatch.setattr(show_gather, "_issue_of", lambda _number: issue)
    monkeypatch.setattr(show_gather, "_store", lambda: store)
    monkeypatch.setattr(
        show_command,
        "_board_or_graph",
        lambda _repo, _n: ({"schema": "dev-org.issue.v1", "issue": 13}, False),
    )
    monkeypatch.setattr(board_wiring, "show_pull_requests", object)


def _used_row(capsys: pytest.CaptureFixture[str]) -> str:
    """The ``used`` row ``dev-org show 13`` prints, its wrapped lines joined."""
    assert cli.main(["show", "13"]) == 0
    lines = capsys.readouterr().out.splitlines()
    start = next(index for index, line in enumerate(lines) if line.startswith("used "))
    row = [lines[start]]
    row.extend(line.strip() for line in _continued(lines[start + 1 :]))
    return " ".join(row)


def _continued(lines: list[str]) -> list[str]:
    """The lines that carry a row on, up to the next row."""
    carried: list[str] = []
    for line in lines:
        if not line.startswith(" " * 9):
            break
        carried.append(line)
    return carried


def _shown_json(capsys: pytest.CaptureFixture[str]) -> dict[str, object]:
    """The object ``dev-org show 13 --json`` prints."""
    assert cli.main(["show", "13", "--json"]) == 0
    shown: dict[str, object] = json.loads(capsys.readouterr().out)
    return shown


def test_show_prints_an_end_reports_claimed_time_tokens_and_money(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without usage records, the end report's figures read ``41k tokens`` and ``USD 0.12``."""
    _hold(monkeypatch, _store("delivery.finished", {"reason": "done", "used": _USED}))
    row = _used_row(capsys)
    assert row == "used     12m 00s (claimed), 41k tokens (claimed), USD 0.12 (claimed)"


def test_show_reads_unknown_never_zero_for_what_the_end_report_left_out(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A report that named only its time leaves tokens and money ``unknown``, and ``null``."""
    _hold(monkeypatch, _store("session.ended", {"used": {"engine_s": 90}}))
    row = _used_row(capsys)
    assert row == "used     1m 30s (claimed), tokens unknown, money unknown"
    assert " 0 " not in row
    shown = _shown_json(capsys)
    assert (shown["used_engine_s"], shown["used_tokens"], shown["used_money"]) == (90, None, None)


def test_show_json_carries_the_end_reports_figures_as_added_fields(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--json`` keeps its fields and adds the same three figures the text shows."""
    _hold(monkeypatch, _store("delivery.finished", {"reason": "done", "used": _USED}))
    shown = _shown_json(capsys)
    assert (shown["schema"], shown["issue"]) == ("dev-org.issue.v1", 13)
    assert shown["used_engine_s"] == 720
    assert shown["used_tokens"] == 41_000
    assert shown["used_money"] == [{"currency": "USD", "amount": "0.12"}]
