"""``dev-org health`` prints the same screen as main did, on fixed fake facts.

The health command was split into a part that gathers facts and a part that
draws them (issue #1887). This test feeds one fixed set of fake facts (board,
durable log, process table, heartbeat and trace) through the real command and
compares every printed line with the screen main printed before the split,
kept in ``tests/fixtures/health_main_output.txt``. A difference means the move
changed behaviour.
"""

from __future__ import annotations

import argparse
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from dev_org.entries.cli import cli_view
from dev_org.entries.commands import health
from dev_org.model.board.board import BoardIssue

NOW = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
MERGE = health.MergePass(
    last_ts=NOW.timestamp() - 1200,
    silent_bound_s=900,
    longest_call_s=40,
    longest_call="gh pr list",
    silent=True,
)
#: The repository root; the fixture stays in the shared tests folder, which another test also reads.
ROOT = Path(__file__).resolve().parents[6]
EXPECTED = ROOT / "tests" / "fixtures" / "health_main_output.txt"


def _board(_repo: str) -> list[BoardIssue]:
    return [
        BoardIssue("10", "Ready work", labels=frozenset({"priority:1", "ready"})),
        BoardIssue(
            "11",
            "Held by a pull request",
            labels=frozenset({"priority:1"}),
            has_open_pr=True,
            body="## Expected files\n- src/a.py",
        ),
        BoardIssue(
            "12",
            "Waits on a dependency",
            labels=frozenset({"priority:1", "ready"}),
            dependencies={"10": "open"},
        ),
        BoardIssue("13", "Has a branch", has_branch=True, body="## Expected files\n- src/b.py"),
    ]


def _rows() -> list[dict[str, object]]:
    def row(number: str, status: str, hours_ago: float) -> dict[str, object]:
        when = (NOW - timedelta(hours=hours_ago)).isoformat()
        return {
            "task_id": f"t-GH-{number}",
            "external_id": number,
            "title": f"Session {number}",
            "status": status,
            "data_updated_at": when,
        }

    return [row("10", "running", 0.1), row("11", "running", 3), row("13", "failed", 1), row("14", "done", 2)]


def _records() -> list[dict[str, object]]:
    def at(hours_ago: float) -> str:
        return (NOW - timedelta(hours=hours_ago)).isoformat()

    return [
        {
            "event_type": "loop.failed",
            "occurred_at": at(1),
            "payload": {"external_id": "13", "error": "refused", "why": "a file is held", "next": "wait"},
        },
        {"event_type": "session.engine_error", "occurred_at": at(2), "payload": {"model": "engy/x"}},
        {"event_type": "session.usage", "occurred_at": at(3), "payload": {"model": "engy/x", "retries": 2}},
    ]


def _screen(monkeypatch, capsys) -> list[str]:
    monkeypatch.setenv("TZ", "Europe/Oslo")  # the screen prints local times
    time.tzset()
    monkeypatch.setattr(health, "_now", lambda: NOW)
    monkeypatch.setattr(health, "_board", _board)
    monkeypatch.setattr(health, "_trace_rows", _rows)
    monkeypatch.setattr(health, "_live_issues", lambda: {"10", "11"})
    monkeypatch.setattr(health, "_loop_running", lambda: True)
    monkeypatch.setattr(health, "_blocked", lambda: None)
    monkeypatch.setattr(health, "_merge_pass_heartbeat", lambda **_: MERGE)
    monkeypatch.setattr(health.service, "read_trace_records", lambda _path: _records())
    monkeypatch.setattr(cli_view, "view_width", lambda: 100)
    monkeypatch.setattr(cli_view, "ascii_marks", lambda: True)
    monkeypatch.setattr(cli_view, "colour_allowed", lambda: False)
    try:
        assert health.health(argparse.Namespace()) == 0
    finally:
        monkeypatch.undo()
        time.tzset()
    return capsys.readouterr().out.splitlines()


def test_the_health_screen_is_the_same_as_mains(monkeypatch, capsys) -> None:
    """Every line of the screen equals the line main printed for the same facts."""
    expected = EXPECTED.read_text(encoding="utf-8").splitlines()
    assert _screen(monkeypatch, capsys) == expected
