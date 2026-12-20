"""A broken stall rule files one prio:1 lesson issue (issue #1678, epic #1605)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING

from dev_org.core import merge_pass
from dev_org.core.stall import lesson as stall_lesson
from dev_org.core.stall import watch as stall_watch

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


class FakeBoard:
    """An in-memory board with the lesson surface; it may be told to be unreachable."""

    def __init__(self, *, down: bool = False) -> None:
        self.issues: dict[str, dict[str, object]] = {}
        self.comments: list[tuple[str, str]] = []
        self.down = down

    def _check(self) -> None:
        if self.down:
            msg = "GitHub API unreachable: connection refused"
            raise RuntimeError(msg)

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        self._check()
        return [
            {"number": n, "title": i["title"]}
            for n, i in self.issues.items()
            if label in i["labels"]  # type: ignore[operator]
        ]

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        self._check()
        number = str(1700 + len(self.issues))
        self.issues[number] = {"title": title, "body": body, "labels": labels, "milestone": milestone}
        return number

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self._check()
        self.comments.append((external_id, body))


def _trace(path: Path, subject: str) -> Path:
    """A trace with records around a stall of the subject, and one unrelated record."""
    rows = [
        {"event_type": "merge.skipped", "payload": {"pr": subject, "reason": "PR #1187 is merging"}},
        {"event_type": "merge.skipped", "payload": {"pr": "PR #42"}},
        {"event_type": "flow.stalled", "payload": {"rule": "green-not-armed", "subject": subject}},
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


STALL = {
    "rule": "green-not-armed",
    "subject": "PR #1597",
    "age_seconds": 600,
    "reason": "PR #1187 is merging",
}


def test_first_stall_files_one_prio_1_issue_with_facts_and_criterion(tmp_path: Path) -> None:
    board = FakeBoard()
    events: list[tuple[str, dict[str, object]]] = []
    trace = _trace(tmp_path / "follow.jsonl", "PR #1597")
    stall_lesson.file_lessons([STALL], board, lambda e, p: events.append((e, p)), trace)
    assert len(board.issues) == 1
    issue = next(iter(board.issues.values()))
    assert issue["labels"] == ("prio:1",)
    body = str(issue["body"])
    assert "`green-not-armed`" in body
    assert "PR #1597" in body
    assert "10 minutes" in body
    assert '"merge.skipped"' in body
    assert '"flow.stalled"' in body
    assert "PR #42" not in body
    assert "A test replays the trace excerpt" in body
    assert events == [
        ("flow.lesson_filed", {"rule": "green-not-armed", "subject": "PR #1597", "issue": "issue #1700"})
    ]


def test_later_stall_comments_on_open_lesson_even_after_a_restart(tmp_path: Path) -> None:
    """The open lesson is read from the board, so a fresh call (a restarted loop) still finds it."""
    board = FakeBoard()
    trace = _trace(tmp_path / "follow.jsonl", "PR #1610")
    stall_lesson.file_lessons([STALL], board, lambda *_: None, trace)
    # a new call holds no memory of the first: only the board knows the lesson
    later = {**STALL, "subject": "PR #1610", "age_seconds": 900}
    events: list[tuple[str, dict[str, object]]] = []
    stall_lesson.file_lessons([later], board, lambda e, p: events.append((e, p)), trace)
    assert len(board.issues) == 1
    assert len(board.comments) == 1
    number, comment = board.comments[0]
    assert number == "1700"
    assert "PR #1610" in comment
    assert '"flow.stalled"' in comment
    assert events[0][0] == "flow.lesson_commented"


def test_two_stalls_of_one_rule_in_one_pass_file_one_issue(tmp_path: Path) -> None:
    board = FakeBoard()
    stalls = [STALL, {**STALL, "subject": "PR #1598"}]
    stall_lesson.file_lessons(stalls, board, lambda *_: None, tmp_path / "missing.jsonl")
    assert len(board.issues) == 1
    assert len(board.comments) == 1


def test_unreachable_github_records_lesson_failed(tmp_path: Path) -> None:
    events: list[tuple[str, dict[str, object]]] = []
    stall_lesson.file_lessons(
        [STALL], FakeBoard(down=True), lambda e, p: events.append((e, p)), tmp_path / "t"
    )
    assert [e for e, _ in events] == ["flow.lesson_failed"]
    assert "unreachable" in str(events[0][1]["error"])


def test_merge_pass_files_lesson_and_is_never_stopped_by_github(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In the real merge hook a stall files a lesson; with GitHub down the pass still answers."""
    monkeypatch.setattr(stall_watch, "STATE_PATH", tmp_path / "s.json")
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path))
    # a red PR that was already pending for 20 minutes stalls on this pass
    stall_watch.tend(
        [stall_watch.Broken(stall_watch.RED_NOT_HANDED_BACK, "PR #9")], _past(), "r", lambda *_: None
    )
    events: list[str] = []
    down = FakeBoard(down=True)
    reason = stall_watch.watched_pass(
        [{"number": 9, "checks": "FAILURE"}],
        down,
        lambda _s: SimpleNamespace(reason="nothing to merge"),
        lambda e, _p: events.append(e),
    )
    assert reason.startswith("nothing to merge")
    assert "flow.stalled" in events
    assert "flow.lesson_failed" in events

    (tmp_path / "s.json").unlink()
    stall_watch.tend(
        [stall_watch.Broken(stall_watch.RED_NOT_HANDED_BACK, "PR #9")], _past(), "r", lambda *_: None
    )
    up = FakeBoard()
    stall_watch.watched_pass(
        [{"number": 9, "checks": "FAILURE"}], up, lambda _s: SimpleNamespace(reason="nothing to merge"), None
    )
    assert [i["title"] for i in up.issues.values()] == ["Lesson: stall rule red-not-handed-back broke"]


def _past() -> datetime:
    return datetime.now(UTC) - timedelta(minutes=30)
