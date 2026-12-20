"""The merge-rate diagnosis lives in a folder of its own (issue #2022).

The move into ``dev_org.core.flow`` changes no behaviour: the 18 December
merge stall, replayed through the moved diagnosis, gives exactly the
findings it gave from the old ``flow_diagnosis`` module.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from dev_org.core.flow import FlowView, events
from dev_org.core.flow.diagnosis import diagnose
from dev_org.follow import trace as follow_trace

CORE = Path(__file__).resolve().parents[1] / "src" / "dev_org" / "core"
TRACE = Path(__file__).parent / "fixtures" / "trace_20261218_merge_stall.jsonl"

#: The findings the old ``dev_org.core.flow_diagnosis`` gave for this
#: replay, recorded before the move: kind, subjects, minutes, issues, attempts.
BEFORE_THE_MOVE = [
    ("merge-skipped-again", ("PR #1187", "PR #1597"), 108, (), ()),
    ("merge-conflict-at-head", ("PR #1187", "PR #1597"), 54, (), ()),
    ("engine-stops-early", (), 4, (1583,), ("a-t-GH-1583-1",)),
]


def test_the_flow_folder_holds_every_part_and_no_flow_file_is_left_at_the_top() -> None:
    parts = {path.name for path in (CORE / "flow").glob("*.py")}
    assert parts >= {"__init__.py", "events.py", "rate.py", "hourly.py", "diagnosis.py", "response.py"}
    assert sorted(path.name for path in CORE.glob("flow*.py")) == []


def test_the_event_log_view_stays_importable_from_the_folder() -> None:
    assert FlowView is events.FlowView


def test_the_replayed_merge_stall_gives_the_same_findings_as_before_the_move() -> None:
    until = datetime(2026, 12, 18, 12, 24, tzinfo=UTC)
    result = diagnose(follow_trace.read_trace(TRACE), since=until - timedelta(hours=1), until=until)
    found = [(f.kind, f.subjects, f.minutes, f.issues, f.attempts) for f in result.findings]
    assert found == BEFORE_THE_MOVE
