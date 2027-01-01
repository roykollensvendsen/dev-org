"""A rate drop names its merge-side causes and blames no engine for them (issue #4131)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from dev_org.core.observe.flow.flow.diagnosis import diagnose
from dev_org.core.observe.flow.flow.merge_side_findings import broken_rules, engine_side, merge_side_explains
from dev_org.core.observe.flow.flow.rate import DROPPED
from dev_org.core.observe.flow.flow.response import FlowResponse

#: The 18 December drop, 13.24 Oslo time.
FALL = datetime(2026, 12, 18, 12, 24, tzinfo=UTC)
SINCE = FALL - timedelta(hours=2)
TRACE = Path(__file__).parent / "fixtures" / "rate_drop_1812.jsonl"


def _trace() -> list[dict[str, object]]:
    return [json.loads(line) for line in TRACE.read_text(encoding="utf-8").splitlines() if line.strip()]


class _Board:
    """A board double that keeps the lessons it is asked to file."""

    def __init__(self) -> None:
        self.titles: list[str] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del body, labels, milestone
        self.titles.append(title)
        return str(3000 + len(self.titles))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id, body


def _stall(rule: str, subject: str, at: datetime, age_s: int) -> dict[str, object]:
    payload = {"rule": rule, "subject": subject, "age_seconds": age_s}
    return {"event_type": "flow.stalled", "occurred_at": at.isoformat(), "payload": payload}


def test_each_broken_rule_is_one_finding_with_pr_rule_and_minutes() -> None:
    """Two stall records of two rules give two findings, each with its PR, rule and age."""
    records = [
        _stall("conflict-left", "PR #10", FALL - timedelta(minutes=30), 600),
        _stall("red-ready-pr", "PR #11", FALL - timedelta(minutes=20), 1200),
    ]
    found = diagnose(records, since=SINCE, until=FALL)
    kinds = [f.kind for f in found.findings if f.kind in {"merge-conflict-left", "merge-red-ready-pr"}]
    assert sorted(kinds) == ["merge-conflict-left", "merge-red-ready-pr"]
    assert sorted(broken_rules(found)) == [("PR #10", "conflict-left", 40), ("PR #11", "red-ready-pr", 40)]


def test_a_merge_only_drop_files_no_engine_lesson_and_starts_no_investigation() -> None:
    """With merge-side findings and no engine-side cause, nothing blames the engines."""
    board, started = _Board(), list[str]()
    trace = _trace()
    respond = FlowResponse(read=lambda: trace, board=board, investigate=started.append)
    result = respond.on_event(DROPPED, {}, FALL)
    assert result is not None
    assert board.titles
    assert all("engine" not in title.lower() for title in board.titles)
    assert started == []
    assert not result.investigated


def test_the_18_december_replay_names_the_head_conflict_and_the_red_ready_pr() -> None:
    """Replayed from 18 December, the diagnosis names PR #1599 at the head and the red PR #1580."""
    found = diagnose(_trace(), since=SINCE, until=FALL)
    assert merge_side_explains(found)
    assert not engine_side(found.findings)
    rules = {(subject, rule) for subject, rule, _minutes in broken_rules(found)}
    assert ("PR #1599", "conflict-left") in rules
    assert ("PR #1580", "red-ready-pr") in rules
    red = {(s, r): m for s, r, m in broken_rules(found)}[("PR #1580", "red-ready-pr")]
    assert red >= 180  # three hours red while ready (issue #1593)
    kinds = {f.kind for f in found.findings}
    assert {"merge-conflict-at-head", "merge-red-past-limit"} <= kinds
