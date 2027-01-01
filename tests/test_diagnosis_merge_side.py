"""The flow diagnosis reads the merge side from the stall watch's own records (epic #1605).

On 18 December the merge rate fell while every cause sat on the merge side,
but the diagnosis read only the delivery side and filed an engine lesson
(issue #1583), missing the conflicted pull request at the head of the queue.
This step makes the diagnosis read the stall watch's ``flow.stalled``
records too: each rule becomes one ``merge-<rule>`` finding (issue #1623)
that names the pull request, the rule and the minutes it stayed stalled.
The three tests here prove that reading, against a 18 December trace, and
that a window whose stall records are absent changes nothing else.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.diagnosis import diagnose
from dev_org.foundation.state.trace_records.trace import read_trace

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

DROP = datetime(2026, 12, 18, 12, 24, tzinfo=UTC)  # 13.24 (Oslo), the moment the rate fell
#: The 18 December trace: a conflict left at the head of the queue and a red ready PR.
TRACE = Path(__file__).parent / "fixtures" / "trace_2026-12-18_merge_side.jsonl"


def _stalled(rule: str, subject: str, at: datetime, minutes: int) -> dict[str, object]:
    """One ``flow.stalled`` record: the broken rule, its subject, and how long it had stalled."""
    return {
        "event_type": "flow.stalled",
        "occurred_at": at.isoformat(),
        "payload": {"rule": rule, "subject": subject, "age_seconds": minutes * 60, "reason": ""},
    }


def _kinds(records: Sequence[Mapping[str, object]]) -> dict[str, object]:
    result = diagnose(records, since=DROP - timedelta(hours=1), until=DROP)
    return {finding.kind: finding for finding in result.findings}


def test_each_stall_rule_becomes_a_merge_side_finding_with_its_rule_pr_and_minutes() -> None:
    """Epic #1605 AC1: every broken rule in the window is one merge-side finding.

    A finding names its rule, the pull requests it covers, and the minutes
    each stayed stalled between the record's age and the window's end.
    """
    records = [
        # a stall written 30 minutes before the drop that had already run 30 minutes
        _stalled("conflict-left", "PR #1187", DROP - timedelta(minutes=30), 30),
        _stalled("red-ready-pr", "PR #1573", DROP - timedelta(minutes=40), 200),
    ]
    found = _kinds(records)
    conflict, red = found["merge-conflict-left"], found["merge-red-ready-pr"]
    assert conflict.subjects == ("PR #1187",)  # type: ignore[attr-defined]
    # the 30-minute age reaches back past the record's time, to 60 minutes before the drop
    assert conflict.evidence == {"rule": "conflict-left", "stalled_minutes": {"PR #1187": 60}}  # type: ignore[attr-defined]
    assert red.evidence == {"rule": "red-ready-pr", "stalled_minutes": {"PR #1573": 240}}  # type: ignore[attr-defined]
    assert red.minutes == 240  # type: ignore[attr-defined]
    assert sorted(k for k in found if k.startswith("merge-")) == [
        "merge-conflict-left",
        "merge-red-ready-pr",
    ]


def test_a_stall_record_outside_the_window_is_not_reported() -> None:
    """A stall that ended before the window's start never becomes a merge-side finding.

    The diagnosis reads the stalls of its window (epic #1605 AC1). One still
    open at the window's start is among them (issue #4445); one that ended
    before it must not turn into a merge-<rule> cause.
    """
    before = _stalled("conflict-left", "PR #1187", DROP - timedelta(hours=3), 300)
    ended = {
        **before,
        "event_type": "flow.unstalled",
        "occurred_at": (DROP - timedelta(hours=2)).isoformat(),
    }
    found = _kinds([before, ended])
    assert not any(kind.startswith("merge-") for kind in found)


def test_the_eighteenth_drop_names_pr_1187s_conflict_as_a_merge_side_finding() -> None:
    """Epic #1605 AC2: the replayed 18 December drop reads PR #1187's conflict.

    The stall watch recorded PR #1187 left in conflict with main
    (issue #2763); the diagnosis turns that one stall record into a
    ``merge-conflict-left`` finding naming the PR and its stalled minutes.
    """
    records = read_trace(TRACE)
    found = _kinds(records)
    conflict = found["merge-conflict-left"]
    assert conflict.subjects == ("PR #1187",)  # type: ignore[attr-defined]
    assert conflict.evidence["rule"] == "conflict-left"  # type: ignore[attr-defined]
    assert conflict.evidence["stalled_minutes"] == {"PR #1187": 54}  # type: ignore[attr-defined]
    # the conflict sat past its limit before the drop, so it is a stall rule finding,
    # not only the queue's own conflict-at-head from the merge pass messages
    assert found["merge-conflict-at-head"].subjects == ("PR #1187", "PR #1597")  # type: ignore[attr-defined]


def test_a_window_with_no_stall_records_keeps_its_findings() -> None:
    """Epic #1605 AC3: dropping the stall watch's records only drops the findings they gave.

    A replay of the same trace with its ``flow.stalled`` records left out
    returns the whole delivery-side and merge-pass findings unchanged; the
    two stall-rule findings alone vanish.
    """
    with_stalls = _kinds(read_trace(TRACE))
    quiet = _kinds([r for r in read_trace(TRACE) if r.get("event_type") != "flow.stalled"])
    stall_rules = {"merge-conflict-left", "merge-red-ready-pr"}
    assert not set(quiet) & stall_rules
    assert quiet == {k: v for k, v in with_stalls.items() if k not in stall_rules}
