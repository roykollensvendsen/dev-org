"""A merge-side finding quotes the stall watch's trace line, and files its own lesson (issue #4333)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.diagnosis import diagnose
from dev_org.core.observe.flow.flow.merge_side_findings import engine_side
from dev_org.core.observe.flow.flow.rate import DROPPED
from dev_org.core.observe.flow.flow.response import FlowResponse
from dev_org.foundation.state.trace_records import trace as follow_trace

if TYPE_CHECKING:
    from collections.abc import Mapping

TRACE = (Path(__file__).resolve().parents[7] / "tests") / "fixtures" / "trace_2026-12-18_merge_side.jsonl"
DROP = datetime(2026, 12, 18, 12, 24, tzinfo=UTC)  # 13.24 (Oslo)


class _Board:
    """A board double that keeps the lessons it is asked to file."""

    def __init__(self) -> None:
        self.filed: dict[str, str] = {}

    def fetch_changes(self) -> list[dict[str, object]]:
        return []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del labels, milestone
        self.filed[title] = body
        return str(4400 + len(self.filed))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id, body


def _merge_side_only() -> list[Mapping[str, object]]:
    """The 18 December trace around PR #1187 and PR #1597, the engine's own records left out."""
    kept = {"flow.stalled", "loop.merge"}
    return [r for r in follow_trace.read_trace(TRACE) if r.get("event_type") in kept]


def test_the_eighteenth_conflict_at_the_head_quotes_its_stall_line() -> None:
    """The stall record for PR #1187 gives one finding with its rule, PR, minutes and trace line."""
    result = diagnose(follow_trace.read_trace(TRACE), since=DROP - timedelta(hours=1), until=DROP)
    kinds = {finding.kind: finding for finding in result.findings}
    conflict = kinds["merge-conflict-left"]
    assert conflict.subjects == ("PR #1187",)
    assert conflict.evidence["rule"] == "conflict-left"
    assert conflict.minutes == 54  # from 12.30 until 13.24 (Oslo)
    assert len(conflict.lines) == 1
    record = json.loads(conflict.lines[0])
    assert record["event_type"] == "flow.stalled"
    assert "head of the queue" in record["payload"]["reason"]
    assert kinds["merge-conflict-at-head"].subjects == ("PR #1187", "PR #1597")


def test_a_merge_side_finding_files_its_lesson_and_is_no_early_stop() -> None:
    """The drop's merge-side findings file lessons quoting the line; none counts as an early stop."""
    trace = _merge_side_only()
    found = diagnose(trace, since=DROP - timedelta(hours=2), until=DROP)
    assert not engine_side(found.findings)
    assert "engine-stops-early" not in {finding.kind for finding in found.findings}
    board, started = _Board(), list[str]()
    respond = FlowResponse(read=lambda: trace, board=board, investigate=started.append)
    assert respond.on_event(DROPPED, {}, DROP) is not None
    bodies = "\n".join(board.filed.values())
    assert "kind=merge-conflict-left" in bodies
    assert "kind=engine-stops-early" not in bodies
    assert "a merge conflict with main at the head of the queue" in bodies
    assert started == []
