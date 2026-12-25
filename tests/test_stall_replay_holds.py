"""Replay the two hold and stale-state stalls of 18 Dec through the merge pass's hook (issue #4200).

Epic #1605 named four merge-side stalls. Two are about holds and stale
states: the CI hold put ``needs:human`` back on PR #1584 after the owner
removed it (issue #1602), and issue #1600 showed as running long after it
closed. Each fixture line holds the time of one merge pass, the PR snapshots
the hold had shaped, and the running attempts the pass read. The replay runs
``watched_pass`` on a fake clock and a fake board, as the loop does.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from dev_org.core import ci_hold, merge_pass
from dev_org.core.stall import hold_put_back
from dev_org.core.stall import lesson as stall_lesson
from dev_org.core.stall import watch as stall_watch

FIXTURES = Path(__file__).parent / "fixtures" / "stall_replay_holds"
Event = tuple[datetime, str, dict[str, object]]


@dataclass(frozen=True)
class Stall:
    """One stall of 18 Dec: its fixture, rule, subject, and the time it began."""

    fixture: str
    rule: str
    subject: str
    began: datetime


#: The owner took needs:human off PR #1584 before the 09.06 UTC pass, which put it back.
HOLD = Stall(
    "stall_1602.jsonl", stall_watch.HOLD_PUT_BACK, "PR #1584", datetime(2026, 12, 18, 9, 6, tzinfo=UTC)
)
#: Issue #1600 closed before the 09.20 UTC pass while its attempt still showed as running.
CLOSED = Stall(
    "stall_1600.jsonl", stall_watch.LANE_ON_CLOSED, "issue #1600", datetime(2026, 12, 18, 9, 20, tzinfo=UTC)
)
STALLS = [HOLD, CLOSED]


class FakeBoard:
    """A board in memory: the lesson step's only way out, so no GitHub call is made."""

    def __init__(self) -> None:
        self.issues: list[dict[str, object]] = []
        self.created: list[dict[str, object]] = []
        self.comments: list[tuple[str, str]] = []

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        return list(self.issues) if label == stall_lesson.LABEL else []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        number = str(9000 + len(self.created))
        issue: dict[str, object] = {"number": number, "title": title, "body": body, "labels": labels}
        del milestone
        self.created.append(issue)
        self.issues.append(issue)
        return number

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


@dataclass(frozen=True)
class _Outcome:
    """What one merge pass answers; the hook reads only its reason."""

    reason: str


def _no_merge(_snapshots: object) -> _Outcome:
    return _Outcome("no mergeable PR")


def _passes(stall: Stall) -> list[dict[str, Any]]:
    lines = (FIXTURES / stall.fixture).read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _replay(stall: Stall, board: FakeBoard, memory: Path, monkeypatch: pytest.MonkeyPatch) -> list[Event]:
    """Every event the merge pass records over the fixture, with the fake clock's time."""
    monkeypatch.setattr(stall_watch, "STATE_PATH", memory)
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", memory.with_name("likeness.json"))
    monkeypatch.setattr(stall_lesson, "trace_path", lambda: FIXTURES / stall.fixture)
    events: list[Event] = []
    for row in _passes(stall):
        now = datetime.fromisoformat(str(row["at"]))

        def record(event: str, payload: dict[str, object], at: datetime = now) -> None:
            events.append((at, event, payload))

        live = stall_watch.LiveFacts(lanes=row.get("lanes", []), now=now)
        stall_watch.watched_pass(row["snapshots"], board, _no_merge, record, live)
    return events


def _named(events: list[Event], name: str) -> list[Event]:
    return [one for one in events if one[1] == name]


def _caught(stall: Stall, events: list[Event]) -> tuple[datetime, dict[str, object]]:
    stalled = [(at, p) for at, _, p in _named(events, "flow.stalled") if p["rule"] == stall.rule]
    assert len(stalled) == 1, stalled
    return stalled[0]


def test_the_hold_put_back_is_stalled_within_fifteen_minutes_with_the_removal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #1602: the hold put back over the owner's removal is one flow.stalled naming the removal."""
    at, payload = _caught(HOLD, _replay(HOLD, FakeBoard(), tmp_path / "stalls.json", monkeypatch))
    assert payload["subject"] == "PR #1584"
    assert HOLD.began <= at <= HOLD.began + timedelta(minutes=15)
    assert "needs:human was removed" in str(payload["evidence"])
    assert "9f3c1e2" in str(payload["evidence"])


def test_the_closed_issue_shown_running_is_stalled_within_fifteen_minutes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #1600: an attempt still running on the closed issue is one flow.stalled within 15 minutes."""
    at, payload = _caught(CLOSED, _replay(CLOSED, FakeBoard(), tmp_path / "stalls.json", monkeypatch))
    assert (payload["subject"], payload["attempt"]) == ("issue #1600", "att-1600-1")
    assert CLOSED.began <= at <= CLOSED.began + timedelta(minutes=15)


@pytest.mark.parametrize("stall", STALLS, ids=lambda s: s.rule)
def test_each_replay_files_one_lesson_then_comments_never_two(
    stall: Stall, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first replay files one prio:1 lesson; a second one, with it open, comments and files none."""
    board = FakeBoard()
    first = _replay(stall, board, tmp_path / "first.json", monkeypatch)
    assert len(board.created) == 1
    lesson = board.created[0]
    assert lesson["title"] == stall_lesson.title(stall.rule)
    assert lesson["labels"] == ("prio:1", "ready", "type:delivery")
    assert f"- Subject: {stall.subject}\n" in str(lesson["body"])
    assert len(_named(first, "flow.lesson_filed")) == 1
    second = _replay(stall, board, tmp_path / "second.json", monkeypatch)
    assert len(board.created) == 1
    assert [number for number, _ in board.comments] == ["9000"]
    assert len(_named(second, "flow.lesson_commented")) == 1


def test_the_hold_lesson_body_names_the_owners_removal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lesson for the hold put back carries the removal as its evidence line."""
    board = FakeBoard()
    _replay(HOLD, board, tmp_path / "stalls.json", monkeypatch)
    assert "- Evidence: needs:human was removed" in str(board.created[0]["body"])


def test_the_hold_tells_the_watch_where_it_held_the_pr_before(tmp_path: Path) -> None:
    """The CI hold names the head it held before, which is what the watch compares (issue #4200)."""
    memory = ci_hold.HoldMemory(tmp_path / "ci-hold.json")
    raw = {"number": 1584, "head_sha": "9f3c1e2", "changed_paths": [".github/workflows/checks.yml"]}
    first = ci_hold.hold({**raw, "labels": []}, memory=memory)
    again = ci_hold.hold({**raw, "labels": ["needs:human"]}, memory=memory)
    assert (first["ci_held_at"], again["ci_held_at"]) == ("", "9f3c1e2")
    assert hold_put_back.put_back([first, again]) == []


def test_the_hold_as_it_was_on_18_dec_is_named_by_the_watch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real CI hold, without its release, feeds the watch a hold put back it names at once."""
    monkeypatch.setattr(stall_watch, "STATE_PATH", tmp_path / "stalls.json")
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    monkeypatch.setattr(stall_lesson, "trace_path", lambda: FIXTURES / HOLD.fixture)
    monkeypatch.setattr(ci_hold, "_released", lambda *_: False)
    memory = ci_hold.HoldMemory(tmp_path / "ci-hold.json")
    raw = {"number": 1584, "head_sha": "9f3c1e2", "changed_paths": [".github/workflows/checks.yml"]}
    events: list[Event] = []
    for minute, labels in ((0, ["needs:human"]), (6, [])):
        now = HOLD.began + timedelta(minutes=minute - 6)
        shaped = [ci_hold.hold({**raw, "labels": labels}, memory=memory)]

        def record(event: str, payload: dict[str, object], at: datetime = now) -> None:
            events.append((at, event, payload))

        stall_watch.watched_pass(
            shaped, FakeBoard(), _no_merge, record, stall_watch.LiveFacts(lanes=[], now=now)
        )
    at, payload = _caught(HOLD, events)
    assert (at, payload["subject"]) == (HOLD.began, "PR #1584")


def test_todays_hold_lets_the_owners_removal_go(tmp_path: Path) -> None:
    """Replayed through today's CI hold, the owner's removal releases the head: nothing is put back."""
    memory = ci_hold.HoldMemory(tmp_path / "ci-hold.json")
    raw = {"number": 1584, "head_sha": "9f3c1e2", "changed_paths": [".github/workflows/checks.yml"]}
    ci_hold.hold({**raw, "labels": []}, memory=memory)
    released = ci_hold.hold({**raw, "labels": []}, memory=memory)
    assert released.get("ci_released") == "9f3c1e2"
    assert hold_put_back.put_back([released]) == []
