"""The flow diagnosis names a merge-side stall as a cause (issue #2418)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from dev_org.core.observe.flow.flow.diagnosis import diagnose
from dev_org.core.observe.flow.flow.merge_side import MergeSide, delivery_side, merge_side
from dev_org.entries.commands import diagnose as diagnose_command

TRACE = Path(__file__).parent / "fixtures" / "flow_2026-12-18.jsonl"

#: The 18 December drop, 13.24 Oslo time, and the two hours before it.
FALL = datetime(2026, 12, 18, 12, 24, tzinfo=UTC)
SINCE = FALL - timedelta(hours=2)


def _records() -> list[dict[str, object]]:
    return [json.loads(line) for line in TRACE.read_text().splitlines() if line.strip()]


def test_stall_records_and_skips_give_rule_pr_and_age() -> None:
    """Criterion 1: each stall and skip is a row with its rule, pull request and age."""
    found = merge_side(diagnose(_records(), since=SINCE, until=FALL))
    rules = {(m.rule, m.pull_request) for m in found}
    assert ("green-behind-blocker", "PR #1597") in rules
    assert ("skipped-again", "PR #1187") in rules
    assert ("conflict-at-head", "PR #1187") in rules
    assert all(m.age_minutes > 0 for m in found)
    stalled = next(m for m in found if m.rule == "green-behind-blocker")
    assert stalled.age_minutes == 54  # stalled from 11.30 until the window's end at 12.24


def test_replayed_eighteenth_names_pr_1187_at_the_head() -> None:
    """Criterion 2: the 13.24 (Oslo) drop names the conflicting PR #1187 at the queue's head."""
    found = merge_side(diagnose(_records(), since=SINCE, until=FALL))
    head = [m for m in found if m.rule == "conflict-at-head"]
    assert head[0] == MergeSide(
        "conflict-at-head",
        "PR #1187",
        54,
        "PR #1187 in conflict at the head of the merge queue; green PR #1597 waited behind it",
    )


def test_the_json_view_carries_the_merge_side() -> None:
    """Criterion 1 in the real flow: ``dev-org diagnose flow --json`` prints the rows."""
    result = diagnose(_records(), since=SINCE, until=FALL)
    doc = diagnose_command.document(result, now=FALL)
    body = doc.get("body", doc)
    assert isinstance(body, dict)
    rows = body["merge_side"]
    named = {(r["rule"], r["pull_request"]) for r in rows}
    assert ("conflict-at-head", "PR #1187") in named


def test_a_window_without_merge_stall_keeps_the_delivery_side() -> None:
    """Criterion 3: no merge stall gives no merge-side row, and delivery findings stay as they were."""
    quiet = [r for r in _records() if r["event_type"] not in {"loop.merge", "flow.stalled"}]
    without = diagnose(quiet, since=SINCE, until=FALL)
    assert merge_side(without) == ()
    with_stall = diagnose(_records(), since=SINCE, until=FALL)
    assert delivery_side(without) == delivery_side(with_stall)
    assert [f.kind for f in delivery_side(without)] == ["engine-stops-early"]
