"""The daily leak watch files one lesson on a due verdict, and health shows its verdict (issue #5244)."""

from __future__ import annotations

import argparse
import json
from datetime import date
from typing import TYPE_CHECKING

from dev_org.core.merge.main_watch.leak_lesson import LESSON_TITLE, NOT_MEASURED, health_line, read_kept
from dev_org.entries.commands import health
from dev_org.service.loop.loop_wiring import leak_watch

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

DUE = {
    "sandbox": "due",
    "leaks": 3,
    "runs": 10,
    "read": 10,
    "paths": [
        {"path": "~/.local/state/dev-org/trace.jsonl", "runs": 2, "tests": ["tests/test_x.py::test_y"]}
    ],
    "unread": [],
}


class _Board:
    """A lesson board that remembers what was filed and commented."""

    def __init__(self) -> None:
        self.issues: list[dict[str, object]] = []
        self.comments: list[tuple[str, str]] = []

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        return [issue for issue in self.issues if label in str(issue["labels"])]

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del milestone
        self.issues.append({"number": 7, "title": title, "body": body, "labels": labels})
        return "7"

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


def test_a_due_verdict_files_one_lesson_and_then_comments(tmp_path: Path) -> None:
    """The first due day files one prio:1 lesson; the next due day comments on it."""
    board, kept = _Board(), tmp_path / "leak.json"
    first = leak_watch.watch_daily(
        board, lambda *_: None, today=lambda: date(2026, 12, 27), count=lambda: dict(DUE), path=kept
    )
    assert first == "7"
    assert len(board.issues) == 1
    issue = board.issues[0]
    assert issue["title"] == LESSON_TITLE
    assert "prio:1" in str(issue["labels"])
    assert "~/.local/state/dev-org/trace.jsonl" in str(issue["body"])
    assert "seen in 2 runs" in str(issue["body"])
    assert "tests/test_x.py::test_y" in str(issue["body"])
    again = leak_watch.watch_daily(
        board, lambda *_: None, today=lambda: date(2026, 12, 27), count=lambda: dict(DUE), path=kept
    )
    assert again == ""  # the same day counts once
    second = leak_watch.watch_daily(
        board, lambda *_: None, today=lambda: date(2026, 12, 28), count=lambda: dict(DUE), path=kept
    )
    assert second == "7"
    assert len(board.issues) == 1
    assert [number for number, _ in board.comments] == ["7"]


def test_health_shows_the_kept_leak_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each kept verdict reads as its line, and ``dev-org health`` prints it."""
    kept = tmp_path / "leak-count-last.json"
    assert health_line(read_kept(kept)) == NOT_MEASURED
    cases = [
        ({"sandbox": "not_due", "runs": 10}, "test leaks: none in 10 runs"),
        (DUE, "test leaks: 3 writes, sandbox due"),
        ({"sandbox": "unknown", "unread": ["1", "2"]}, "test leaks: unknown (2 runs unread)"),
    ]
    for document, line in cases:
        kept.write_text(json.dumps(document), encoding="utf-8")
        assert health_line(read_kept(kept)) == line
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(health, "_board", lambda _repo: [])
    monkeypatch.setattr(health, "_trace_rows", list)
    monkeypatch.setattr(health, "_live_issues", set)
    monkeypatch.setattr(health, "_loop_running", lambda: True)
    monkeypatch.setattr(health, "_blocked", lambda: None)
    monkeypatch.setattr(health, "_merge_pass_heartbeat", lambda **_: None)
    monkeypatch.setattr("dev_org.service.loop.service.records_of", lambda _path, _kinds: [])
    assert health.health(argparse.Namespace()) == 0
    assert "test leaks: unknown (2 runs unread)" in capsys.readouterr().out.splitlines()
