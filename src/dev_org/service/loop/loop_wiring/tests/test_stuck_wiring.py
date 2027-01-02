"""The merge pass writes ``org.stuck`` from the merges its trace holds (issue #6821)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.watch.stuck import STUCK, StuckWatch
from dev_org.service.loop.loop_wiring.merged_issues import MergedIssues
from dev_org.service.loop.loop_wiring.stall_facts import stuck_record

if TYPE_CHECKING:
    from pathlib import Path

_MERGED_AT = datetime(2027, 1, 2, 6, 0, tzinfo=UTC)


def _merge_line(at: datetime, pr: str) -> str:
    """One trace line of a merge that names no issue."""
    record = {"event_type": "pr.merged", "occurred_at": at.isoformat(), "payload": {"pr": pr}}
    return json.dumps(record) + "\n"


def test_the_newest_merge_in_the_trace_starts_the_quiet(tmp_path: Path) -> None:
    """A merge naming no issue still counts, and the record goes to the pass's sink."""
    trace = tmp_path / "follow.jsonl"
    trace.write_text(_merge_line(_MERGED_AT - timedelta(hours=2), "7") + _merge_line(_MERGED_AT, "8"))
    merged, written = MergedIssues(trace), []
    assert merged.rows({}) == []
    assert merged.newest == _MERGED_AT
    watch = StuckWatch(timedelta(hours=3), _MERGED_AT)
    green = [{"number": 9, "checks": "SUCCESS"}]
    for hours in (2, 4, 5):
        stuck_record(
            watch,
            merged.newest,
            green,
            lambda *event: written.append(event),
            _MERGED_AT + timedelta(hours=hours),
        )
    assert [(kind, payload["since_last_merge_s"]) for kind, payload in written] == [(STUCK, 4 * 3600)]
