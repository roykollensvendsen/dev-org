"""Each acceptance criterion of t-GH-4598, pinned by one test of its own.

The health screen used to be drawn from eleven separate arguments and carried
an exception to the argument-count rule. These tests pin the three criteria of
the slice that made it read one frozen record: that the drawing function takes
one object, that the next-pick row is a function of that object drawn with and
without a ready issue, and that the printed screen is unchanged.
"""

from __future__ import annotations

import argparse
import dataclasses
import inspect
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from dev_org.entries.cli import cli_view
from dev_org.entries.commands import health
from dev_org.entries.commands.status import health_render
from dev_org.model.board.board import BoardIssue

#: A moment both the facts and the screen's own clock agree on.
NOW = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)


def _facts(issues: list[BoardIssue]) -> health_render.HealthFacts:
    """One screen's facts, empty everywhere but the issues the next line reads."""
    return health_render.HealthFacts(
        sessions=[],
        issues=issues,
        live=set(),
        loop_running=True,
        board_ok=True,
        blocked=None,
        repo="roykollensvendsen/dev-org",
        now=NOW,
        style=health_render._Style(width=80, ascii_marks=True, colour=False),  # noqa: SLF001 - the view drawn plain for the test
    )


def _ready_issue() -> BoardIssue:
    """One open prio:1 delivery, ready with its expected files."""
    return BoardIssue(
        "1",
        "A ready delivery",
        labels=frozenset({"prio:1", "ready"}),
        body="## Expected files\n- src/a.py",
    )


def test_criterion_one_render_takes_one_frozen_object() -> None:
    """Criterion 1: ``render`` takes one frozen record of facts and style."""
    assert dataclasses.is_dataclass(health_render.HealthFacts)
    assert health_render.HealthFacts.__dataclass_params__.frozen is True
    params = inspect.signature(health_render.render).parameters
    assert list(params) == ["facts"]  # one argument, so no count exception is needed
    assert health_render.render(_facts([])) != []


def test_criterion_two_next_line_drawn_with_a_ready_issue() -> None:
    """Criterion 2: the next line draws a ready issue from one facts object."""
    assert health_render._next_lines(_facts([_ready_issue()])) == [  # noqa: SLF001
        "next   #1 (prio 1) ready, priority 1"
    ]


def test_criterion_two_next_line_drawn_with_nothing_ready() -> None:
    """Criterion 2: the next line names nothing ready from the same object."""
    assert health_render._next_lines(_facts([])) == ["next   nothing is ready"]  # noqa: SLF001


def test_criterion_three_screen_unchanged(monkeypatch, capsys) -> None:
    """Criterion 3: every printed line matches the screen main printed."""
    expected = Path(__file__).parent / "fixtures" / "health_main_output.txt"

    def board(_repo: str) -> list[BoardIssue]:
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

    def rows() -> list[dict[str, object]]:
        def row(number: str, status: str, hours_ago: float) -> dict[str, object]:
            when = (NOW - timedelta(hours=hours_ago)).isoformat()
            return {
                "task_id": f"t-GH-{number}",
                "external_id": number,
                "title": f"Session {number}",
                "status": status,
                "data_updated_at": when,
            }

        return [
            row("10", "running", 0.1),
            row("11", "running", 3),
            row("13", "failed", 1),
            row("14", "done", 2),
        ]

    def records() -> list[dict[str, object]]:
        def at(hours_ago: float) -> str:
            return (NOW - timedelta(hours=hours_ago)).isoformat()

        return [
            {
                "event_type": "loop.failed",
                "occurred_at": at(1),
                "payload": {"external_id": "13", "error": "refused", "why": "a file is held", "next": "wait"},
            },
            {"event_type": "session.engine_error", "occurred_at": at(2), "payload": {"model": "engy/x"}},
            {
                "event_type": "session.usage",
                "occurred_at": at(3),
                "payload": {"model": "engy/x", "retries": 2},
            },
        ]

    merge = health.MergePass(
        last_ts=NOW.timestamp() - 1200,
        silent_bound_s=900,
        longest_call_s=40,
        longest_call="gh pr list",
        silent=True,
    )
    monkeypatch.setenv("TZ", "Europe/Oslo")
    time.tzset()
    monkeypatch.setattr(health, "_now", lambda: NOW)
    monkeypatch.setattr(health, "_board", board)
    monkeypatch.setattr(health, "_trace_rows", rows)
    monkeypatch.setattr(health, "_live_issues", lambda: {"10", "11"})
    monkeypatch.setattr(health, "_loop_running", lambda: True)
    monkeypatch.setattr(health, "_blocked", lambda: None)
    monkeypatch.setattr(health, "_merge_pass_heartbeat", lambda **_: merge)
    monkeypatch.setattr(health.service, "read_trace_records", lambda _path: records())
    monkeypatch.setattr(cli_view, "view_width", lambda: 100)
    monkeypatch.setattr(cli_view, "ascii_marks", lambda: True)
    monkeypatch.setattr(cli_view, "colour_allowed", lambda: False)
    try:
        assert health.health(argparse.Namespace()) == 0
    finally:
        monkeypatch.undo()
        time.tzset()
    out = capsys.readouterr().out.splitlines()
    assert out == expected.read_text(encoding="utf-8").splitlines()
