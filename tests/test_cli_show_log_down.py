"""``dev-org show`` names a log it cannot read and prints the rest (issue #5999).

The board is a stand-in; the durable log is the one ``show`` opens, made to
fail as an unreachable PostgreSQL does. CLI-R18 asks ``show`` to open as
``status`` does then, mark each row only the log knows ``unknown since
HH:MM``, never 0, and exit 3; ``--json`` marks the same fields ``null``.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta

import pytest

from dev_org import board_wiring, cli
from dev_org.commands import durable_store
from dev_org.commands import show as show_command
from dev_org.commands.status import show_gather
from dev_org.core.board import BoardIssue
from dev_org.state.models import Attempt, Event, Task
from dev_org.state.store import InMemoryStore

_NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)

#: The issue as the board holds it: ready, its files listed, its pull request open.
_ISSUE = BoardIssue(
    external_id="13",
    title="Prices in the cart",
    labels=frozenset({"type:slice", "ready"}),
    body="## Expected files\n\n- src/shop/cart.py\n",
    has_open_pr=True,
)


def _no_log(**_: object) -> None:
    """The durable log refuses the connection, as a stopped PostgreSQL does."""
    raise OSError


def _a_log() -> InMemoryStore:
    """A log that answers: issue 13 with one finished attempt and one event."""
    store = InMemoryStore()
    store.save_task(Task(id="t-GH-13", organization_id="o-1", project_id="p-1", title="Prices"))
    ended = _NOW - timedelta(minutes=10)
    started = _NOW - timedelta(hours=1)
    store.save_attempt(
        Attempt(id="a-1", task_id="t-GH-13", status="completed", started_at=started, ended_at=ended)
    )
    store.append_event(
        Event(
            id="ev-1",
            event_type="session.usage",
            organization_id="o-1",
            project_id="p-1",
            task_id="t-GH-13",
            attempt_id="a-1",
            source="dev-org",
            occurred_at=ended,
            recorded_at=ended,
            payload={"tokens_in": 1_000, "tokens_out": 200},
        )
    )
    return store


@pytest.fixture(autouse=True)
def board(monkeypatch: pytest.MonkeyPatch) -> None:
    """A readable board that holds issue 13, and a UTC clock at 09:31."""
    monkeypatch.setenv("TZ", "UTC")
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.setenv("COLUMNS", "80")
    time.tzset()
    monkeypatch.setattr(show_gather, "_now", lambda: _NOW)
    monkeypatch.setattr(show_gather, "_issue", lambda _repo, _number: _ISSUE)
    monkeypatch.setattr(show_gather, "_issue_of", lambda _number: _ISSUE)
    monkeypatch.setattr(
        show_command,
        "_board_or_graph",
        lambda _repo, _n: ({"schema": "dev-org.issue.v1", "issue": 13, "title": _ISSUE.title}, False),
    )
    monkeypatch.setattr(board_wiring, "show_pull_requests", object)


def _run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], log: object, *args: str
) -> tuple[int, str]:
    """The exit code and what ``dev-org show 13`` printed against one log."""
    monkeypatch.setattr(durable_store, "open_store", log)
    code = cli.main(["show", "13", *args])
    return code, capsys.readouterr().out


def _rows(out: str) -> dict[str, str]:
    """Each row's first line, by its label."""
    return {line.split()[0]: line[9:] for line in out.splitlines() if line[:1].isalpha() and line[8:9] == " "}


def test_a_lost_log_opens_with_the_banner_and_still_prints_the_issue_and_board_facts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Line 1 carries the alarm, the log is named unreachable since 09:31, the board still speaks."""
    _code, out = _run(monkeypatch, capsys, _no_log)
    lines = out.splitlines()

    assert lines[0].startswith("LOG DOWN: ")
    assert "#13 Prices in the cart" in lines[0]
    assert lines[1] == "roykollensvendsen/dev-org, read 09:31 UTC"
    assert "log unreachable since 09:31:" in lines
    assert "the durable log cannot be read" in lines
    assert any(line.startswith("degraded: the durable log") for line in lines)
    rows = _rows(out)
    assert rows["state"] == "checking: pull request open"
    assert rows["ready"].startswith("3 of 3: marked ready, lists its files")
    assert rows["PR"] == "open"


def test_each_row_only_the_log_knows_reads_unknown_since_and_its_count_at_least(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Attempts, claimed usage, cost and the last event read unknown; the count is a floor."""
    _code, out = _run(monkeypatch, capsys, _no_log)
    rows = _rows(out)

    assert rows["attempt"] == "at least 1; who runs it and how it ended unknown since 09:31"
    assert rows["used"] == "unknown since 09:31"
    assert rows["cost"] == "unknown since 09:31"
    assert rows["latest"] == "unknown since 09:31"
    assert rows["you"] == "unknown since 09:31"
    for label in ("attempt", "used", "cost", "latest", "you"):
        assert rows[label].strip()
        assert not rows[label].startswith("0")


def test_show_exits_three_when_the_log_is_lost_and_zero_when_it_answers(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The text form exits 3 under a lost log, and 0 with no banner when the log answers."""
    lost_code, _out = _run(monkeypatch, capsys, _no_log)
    store = _a_log()
    code, out = _run(monkeypatch, capsys, lambda **_: store)

    assert lost_code == 3
    assert code == 0
    assert not out.startswith("LOG DOWN")
    assert "degraded:" not in out


def test_show_json_marks_the_log_fields_null_and_exits_three_when_the_log_is_lost(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--json`` marks attempts, last event and claimed usage ``null``, then exits 3; 0 when read."""
    lost_code, lost_out = _run(monkeypatch, capsys, _no_log, "--json")
    store = _a_log()
    code, out = _run(monkeypatch, capsys, lambda **_: store, "--json")
    lost, read = json.loads(lost_out), json.loads(out)

    assert lost_code == 3
    for name in ("attempts", "last_event", "used_engine_s", "used_tokens", "used_money", "cost_by_phase"):
        assert lost[name] is None, name
    assert lost["log_unreachable"] is True
    assert lost["title"] == "Prices in the cart"
    assert code == 0
    assert read["attempts"] == 1
    assert read["last_event"] == (_NOW - timedelta(minutes=10)).isoformat()
    assert read["used_tokens"] == 1_200
    assert read["log_unreachable"] is False
