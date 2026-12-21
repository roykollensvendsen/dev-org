"""Replay the 18 Dec conflict at the head of the merge queue through the merge pass (issue #2515).

On 18 Dec PR #1187 conflicted with main at the head of the queue, and green
PR #1597 waited behind it with nothing naming the stall. The fixture keeps
only what the stall watch reads: the PR snapshots each merge pass held, with
the time of the pass. Each line is handed to the merge pass's own hook,
``watched_pass``, on a fake clock and a fake board.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core import merge_pass
from dev_org.core.stall import lesson as stall_lesson
from dev_org.core.stall import watch as stall_watch

if TYPE_CHECKING:
    import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "stalls" / "queue_head_conflict.jsonl"
Event = tuple[datetime, str, dict[str, object]]


@dataclass(frozen=True)
class _Outcome:
    """What one merge pass answers; the hook reads only its reason."""

    reason: str


class FakeBoard:
    """A board in memory; it reads no changed files, so no likeness hold applies."""

    def __init__(self) -> None:
        self.issues: list[dict[str, object]] = []
        self.created: list[dict[str, object]] = []
        self.comments: list[tuple[str, str]] = []

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        return list(self.issues) if label == stall_lesson.LABEL else []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        number = str(9000 + len(self.created))
        issue: dict[str, object] = {"number": number, "title": title, "body": body, "labels": labels}
        issue["milestone"] = milestone
        self.created.append(issue)
        self.issues.append(issue)
        return number

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


def _passes() -> list[dict[str, Any]]:
    return [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines() if line.strip()]


def _no_merge(_snapshots: object) -> _Outcome:
    return _Outcome("no mergeable PR; passed over #1187 (merge conflict with main)")


def _replay(board: FakeBoard, memory: Path, monkeypatch: pytest.MonkeyPatch) -> list[Event]:
    """Every event the merge pass records over the fixture, with the fake clock's time."""
    monkeypatch.setattr(stall_watch, "STATE_PATH", memory)
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", memory.with_name("likeness.json"))
    monkeypatch.setattr(stall_lesson, "trace_path", lambda: FIXTURE)
    events: list[Event] = []
    for row in _passes():
        now = datetime.fromisoformat(str(row["at"]))

        def record(event: str, payload: dict[str, object], at: datetime = now) -> None:
            events.append((at, event, payload))

        stall_watch.watched_pass(row["snapshots"], board, _no_merge, record, now=now)
    return events


def _named(events: list[Event], name: str) -> list[Event]:
    return [one for one in events if one[1] == name]


def test_fixture_keeps_the_conflicted_head_and_the_green_pr_behind_it() -> None:
    """Every pass of the fixture holds PR #1187 in conflict ahead of green PR #1597."""
    for row in _passes():
        head, behind = row["snapshots"]
        assert (head["number"], head["mergeable"]) == (1187, "CONFLICTING")
        assert (behind["number"], behind["checks"], behind["mergeable"]) == (1597, "SUCCESS", "MERGEABLE")


def test_replay_records_the_stall_within_fifteen_minutes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The merge pass records one flow.stalled naming the rule and both PRs within 15 minutes."""
    events = _replay(FakeBoard(), tmp_path / "stalls.json", monkeypatch)
    first_passed_over = datetime.fromisoformat(str(_passes()[0]["at"]))
    stalled = _named(events, "flow.stalled")
    assert len(stalled) == 1, stalled
    at, _, payload = stalled[0]
    assert payload["rule"] == stall_watch.GREEN_BEHIND_BLOCKER
    assert (payload["subject"], payload["blocked_by"]) == ("PR #1597", "PR #1187")
    assert at - first_passed_over <= timedelta(minutes=15)


def test_replay_files_one_lesson_then_comments_on_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The first replay files one prio:1 lesson; a second replay of the stall comments on it."""
    board = FakeBoard()
    first = _replay(board, tmp_path / "first.json", monkeypatch)
    assert len(board.created) == 1
    lesson = board.created[0]
    assert lesson["title"] == stall_lesson.title(stall_watch.GREEN_BEHIND_BLOCKER)
    assert lesson["labels"] == (stall_lesson.LABEL,)
    assert "PR #1597" in str(lesson["body"])
    assert len(_named(first, "flow.lesson_filed")) == 1
    second = _replay(board, tmp_path / "second.json", monkeypatch)
    assert len(board.created) == 1
    assert [number for number, _ in board.comments] == ["9000"]
    assert len(_named(second, "flow.lesson_commented")) == 1
