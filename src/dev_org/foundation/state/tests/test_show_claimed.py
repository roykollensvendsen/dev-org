"""``dev-org show`` names what the engine claimed an attempt used (issue #5445, DEL-R43).

The figures are read from the newest attempt's ``session.usage`` records,
helper sessions included, through the real command: the board and the log
are stand-ins, the reading and the writing are the command's own.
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

#: An engine session that reported its tokens, its time and its own money.
_WORK = {
    "tokens_in": 30_000,
    "tokens_out": 6_000,
    "latency_ms": 600_000,
    "money": {"amount": "0.09", "currency": "USD"},
}

#: A helper session of the same attempt.
_HELPER = {
    "tokens_in": 4_000,
    "tokens_out": 1_000,
    "latency_ms": 120_000,
    "money": {"amount": "0.03", "currency": "USD"},
}


def _event(number: int, attempt_id: str, payload: dict[str, object]) -> Event:
    """One ``session.usage`` record of issue 13's attempt, a minute apart."""
    at = _START + timedelta(minutes=number)
    return Event(
        id=f"ev-{number}",
        event_type="session.usage",
        organization_id="o-1",
        project_id="p-1",
        task_id="t-GH-13",
        attempt_id=attempt_id,
        source="dev-org",
        occurred_at=at,
        recorded_at=at,
        payload=payload,
    )


def _store(*payloads: dict[str, object]) -> InMemoryStore:
    """Issue 13 with an old attempt and a newest one holding ``payloads``."""
    store = InMemoryStore()
    store.save_task(Task(id="t-GH-13", organization_id="o-1", project_id="p-1", title="Prices"))
    store.save_attempt(
        Attempt(id="a-1", task_id="t-GH-13", status="failed", started_at=_START, ended_at=_START)
    )
    ended = _START + timedelta(minutes=30)
    store.save_attempt(
        Attempt(
            id="a-2",
            task_id="t-GH-13",
            status="completed",
            started_at=_START + timedelta(minutes=1),
            ended_at=ended,
        )
    )
    store.append_event(_event(0, "a-1", {"tokens_in": 9_000_000, "tokens_out": 0}))
    for number, payload in enumerate(payloads, start=1):
        store.append_event(_event(number, "a-2", payload))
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
    """The ``used`` row ``dev-org show 13`` prints."""
    assert cli.main(["show", "13"]) == 0
    lines = capsys.readouterr().out.splitlines()
    start = next(index for index, line in enumerate(lines) if line.startswith("used "))
    row = [lines[start]]
    for line in lines[start + 1 :]:
        if not line.startswith(" " * 9):
            break
        row.append(line.strip())
    return " ".join(row)


def _shown_json(capsys: pytest.CaptureFixture[str]) -> dict[str, object]:
    """The object ``dev-org show 13 --json`` prints."""
    assert cli.main(["show", "13", "--json"]) == 0
    shown: dict[str, object] = json.loads(capsys.readouterr().out)
    return shown


def test_show_prints_the_newest_attempts_claimed_time_tokens_and_money(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The work and helper sessions add up, and each figure is marked ``(claimed)``."""
    _hold(monkeypatch, _store(_WORK, _HELPER))
    row = _used_row(capsys)
    assert row == "used     12m 00s (claimed), 41k tokens (claimed), USD 0.12 (claimed)"


def test_show_reads_unknown_for_what_the_engine_did_not_report(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No figure is 0 or a settings estimate: a part never reported reads ``unknown``."""
    priced: dict[str, object] = {
        "tokens_in": None,
        "tokens_out": None,
        "price_per_million_in": "2",
        "price_per_million_out": "4",
    }
    _hold(monkeypatch, _store(priced))
    assert _used_row(capsys) == "used     engine time unknown, tokens unknown, money unknown"


def test_show_marks_a_sum_some_sessions_left_out_as_at_least(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A helper session without tokens makes the tokens a floor, never a whole."""
    _hold(monkeypatch, _store(_WORK, {"latency_ms": 60_000}))
    row = _used_row(capsys)
    assert "at least 36k tokens (claimed)" in row
    assert "at least USD 0.09 (claimed)" in row
    assert "11m 00s (claimed)" in row


def test_show_json_carries_the_claimed_figures_and_null_when_unknown(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--json`` adds the three figures as fields of ``dev-org.issue.v1``, ``null`` when unknown."""
    _hold(monkeypatch, _store(_WORK, _HELPER))
    shown = _shown_json(capsys)
    assert shown["schema"] == "dev-org.issue.v1"
    assert shown["used_engine_s"] == 720
    assert shown["used_tokens"] == 41_000
    assert shown["used_money"] == [{"currency": "USD", "amount": "0.12"}]

    _hold(monkeypatch, _store({"tokens_in": None, "tokens_out": None}))
    shown = _shown_json(capsys)
    assert (shown["used_engine_s"], shown["used_tokens"], shown["used_money"]) == (None, None, None)
