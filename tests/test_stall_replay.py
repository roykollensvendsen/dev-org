"""Replay the four merge-side stalls of 18 Dec from their traces (issue #1737, epic #1605).

Each fixture holds one pass per line: the minute on a test clock, the PR
snapshots the merge pass held, and the lanes and skip counts when the stall
needs them. Each replay must give ``flow.stalled`` with the expected rule no
later than 15 minutes after the stall began, and the lesson step must file
one ``prio:1`` lesson on a fake board, or comment on the open one.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dev_org.core.stall import lesson as stall_lesson
from dev_org.core.stall import watch as stall_watch

T0 = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
FIXTURES = Path(__file__).parent / "fixtures"


@dataclass(frozen=True)
class Stall:
    """One stall of 18 Dec: its fixture, rule, subject, and the minute it began."""

    fixture: str
    rule: str
    subject: str
    began: int


STALLS = [
    # PR #1187 conflicted with main at the head of the queue; PR #1597 waited green behind it.
    Stall("stall_conflict_head_of_queue.jsonl", stall_watch.GREEN_BEHIND_BLOCKER, "PR #1597", 0),
    # PR #1573's required check went red at minute 5; a red ready PR is stuck after 30 minutes.
    Stall("stall_red_ready_pr.jsonl", stall_watch.RED_READY_PR, "PR #1573", 35),
    # The CI hold put needs:human back on every pass, so the PR was skipped again and again.
    Stall("stall_ci_hold_relabels.jsonl", stall_watch.SKIPPED_AGAIN, "PR #1584", 0),
    # Issue #1600 closed at minute 20 while its attempt still showed as running.
    Stall("stall_closed_issue_running.jsonl", stall_watch.LANE_ON_CLOSED, "issue #1600", 20),
]


def _passes(fixture: str) -> list[dict[str, object]]:
    lines = (FIXTURES / fixture).read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _replay(stall: Stall, path: Path) -> list[tuple[int, dict[str, object]]]:
    """Every ``flow.stalled`` the watch records over the fixture, with its minute."""
    stalls: list[tuple[int, dict[str, object]]] = []
    for row in _passes(stall.fixture):
        minute = int(row["minute"])  # type: ignore[call-overload]
        now = T0 + timedelta(minutes=minute)
        broken = stall_watch.broken_rules(
            row.get("snapshots") or [],  # type: ignore[arg-type]
            lanes=row.get("lanes") or [],  # type: ignore[arg-type]
            skips=row.get("skips") or {},  # type: ignore[arg-type]
            now=now,
        )

        def note(event: str, payload: dict[str, object], m: int = minute) -> None:
            if event == "flow.stalled":
                stalls.append((m, payload))

        stall_watch.tend(broken, now, "replay of 18 Dec", note, path)
    return stalls


class FakeBoard:
    """A board in memory: the lesson step's only way out, so no GitHub call is made."""

    def __init__(self, open_lessons: list[dict[str, object]] | None = None) -> None:
        self.issues = list(open_lessons or [])
        self.created: list[dict[str, object]] = []
        self.comments: list[tuple[str, str]] = []

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        return list(self.issues) if label == stall_lesson.LABEL else []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        number = str(9000 + len(self.created))
        issue: dict[str, object] = {
            "number": number,
            "title": title,
            "body": body,
            "labels": labels,
            "milestone": milestone,
        }
        self.created.append(issue)
        self.issues.append(issue)
        return number

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


def _caught(stall: Stall, path: Path) -> tuple[int, dict[str, object]]:
    found = [(m, p) for m, p in _replay(stall, path) if p["rule"] == stall.rule]
    assert len(found) == 1, found
    return found[0]


@pytest.mark.parametrize("stall", STALLS, ids=lambda s: s.rule)
def test_replay_names_the_stall_within_fifteen_minutes(stall: Stall, tmp_path: Path) -> None:
    """Each 18 Dec stall gives one flow.stalled with its rule, no later than 15 minutes in."""
    minute, payload = _caught(stall, tmp_path / "s.json")
    assert payload["subject"] == stall.subject
    assert stall.began <= minute <= stall.began + 15


@pytest.mark.parametrize("stall", STALLS, ids=lambda s: s.rule)
def test_replay_files_one_lesson_on_a_fake_board(stall: Stall, tmp_path: Path) -> None:
    """The lesson step files one prio:1 lesson for the replayed stall, with the trace excerpt."""
    _, payload = _caught(stall, tmp_path / "s.json")
    board, events = FakeBoard(), []
    stall_lesson.file_lessons([payload], board, lambda e, p: events.append((e, p)), FIXTURES / stall.fixture)
    assert len(board.created) == 1
    lesson = board.created[0]
    assert lesson["title"] == stall_lesson.title(stall.rule)
    assert lesson["labels"] == (stall_lesson.LABEL,)
    assert f"- Subject: {stall.subject}\n" in str(lesson["body"])
    assert board.comments == []
    assert events == [
        ("flow.lesson_filed", {"rule": stall.rule, "subject": stall.subject, "issue": "issue #9000"})
    ]


@pytest.mark.parametrize("stall", STALLS, ids=lambda s: s.rule)
def test_replay_comments_on_the_open_lesson(stall: Stall, tmp_path: Path) -> None:
    """With a lesson for the rule already open, the replay comments on it and files nothing."""
    _, payload = _caught(stall, tmp_path / "s.json")
    board = FakeBoard([{"number": "1700", "title": stall_lesson.title(stall.rule)}])
    events: list[tuple[str, dict[str, object]]] = []
    stall_lesson.file_lessons([payload], board, lambda e, p: events.append((e, p)), FIXTURES / stall.fixture)
    assert board.created == []
    assert [number for number, _ in board.comments] == ["1700"]
    assert events[0][0] == "flow.lesson_commented"
