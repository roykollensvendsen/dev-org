"""A rate drop names the merge-side stall that began before its window (issue #4445).

On 18 December PR #1187 sat in conflict at the head of the merge queue for
hours, and the diagnosis of the drop at 13.24 (Oslo) named only the engine
side. The stall watch did not exist that day. Here the day's real merge passes
go through today's watch, and the diagnosis reads what the watch writes. The
watch writes a stall once, when its limit passes, so the record comes before
the two hours the diagnosis looks at.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

from dev_org.core.observe.flow.flow.diagnosis import Diagnosis, Finding, diagnose
from dev_org.core.observe.flow.flow.merge_side_findings import broken_rules
from dev_org.core.observe.flow.flow.rate import DROPPED
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.foundation.state.trace_records.trace import read_trace

#: Cut from dev-org's own trace of 18 December: the merge passes and the attempts of the window.
TRACE = (Path(__file__).resolve().parents[7] / "tests") / "fixtures" / "trace_2026-12-18_rate_drop.jsonl"
WINDOW = timedelta(hours=2)

#: How a merge pass that day named a PR whose update on main hit a conflict.
_CONFLICTED = re.compile(r"#(\d+) not updated")

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
SINCE = NOW - WINDOW
Record = dict[str, object]


def _trace() -> list[Record]:
    return [dict(record) for record in read_trace(TRACE)]


def _at(record: Record) -> datetime:
    return datetime.fromisoformat(str(record["occurred_at"]))


def _event(event: str, at: datetime, payload: Record) -> Record:
    return {"event_type": event, "occurred_at": at.isoformat(), "payload": payload}


def _watched(records: list[Record], memory: Path) -> list[Record]:
    """What today's stall watch writes over the trace's own merge passes."""
    written: list[Record] = []
    for merge_pass in [r for r in records if r["event_type"] == "loop.merge"]:
        at, payload = _at(merge_pass), merge_pass["payload"]
        assert isinstance(payload, dict)
        text = str(payload["pass"])
        snapshots = [
            {"number": int(number), "draft": False, "checks": "SUCCESS", "mergeable": "CONFLICTING"}
            for number in _CONFLICTED.findall(text)
        ]

        def record(event: str, facts: Record, when: datetime = at) -> None:
            written.append(_event(event, when, facts))

        stall_watch.tend(stall_watch.broken_rules(snapshots, now=at), at, text, record, memory)
    return written


def _drop(records: list[Record]) -> datetime:
    return next(_at(r) for r in records if r["event_type"] == DROPPED)


def _diagnosed(records: list[Record], until: datetime) -> dict[str, Finding]:
    return {f.kind: f for f in _diagnosis(records, until).findings}


def _diagnosis(records: list[Record], until: datetime) -> Diagnosis:
    return diagnose(records, since=until - WINDOW, until=until)


def _stalled(rule: str, subject: str, at: datetime, minutes: int) -> Record:
    return _event("flow.stalled", at, {"rule": rule, "subject": subject, "age_seconds": minutes * 60})


def _unstalled(rule: str, subject: str, at: datetime) -> Record:
    return _event("flow.unstalled", at, {"rule": rule, "subject": subject})


def test_the_real_18_december_drop_names_pr_1187_beside_the_engine_side(tmp_path: Path) -> None:
    """Criterion 2: the real passes give PR #1187's conflict next to the finding the drop had."""
    records = _trace()
    until = _drop(records)
    stalls = _watched(records, tmp_path / "stalls.json")
    assert [_at(r) < until - WINDOW for r in stalls] == [True]  # written once, before the window

    before, after = _diagnosed(records, until), _diagnosed([*records, *stalls], until)
    conflict = after["merge-conflict-left"]
    assert conflict.subjects == ("PR #1187",)
    assert conflict.minutes >= 240  # in conflict on every pass since 08.34 (Oslo)
    heads = [_CONFLICTED.findall(str(r["payload"])) for r in records if r["event_type"] == "loop.merge"]
    assert {named[0] for named in heads} == {"1187"}  # the queue's head on every pass
    assert "evidence-refused" in before  # how today's diagnosis names lesson #1583's attempts
    assert {kind: f for kind, f in after.items() if kind != "merge-conflict-left"} == before


def test_each_broken_rule_gives_one_finding_wherever_its_stall_began() -> None:
    """Criterion 1: one finding per rule, with its PRs and minutes, from in and before the window."""
    records = [
        _stalled("red-ready-pr", "PR #11", SINCE - timedelta(minutes=30), 30),
        _stalled("conflict-left", "PR #10", SINCE + timedelta(minutes=60), 120),
        _stalled("red-ready-pr", "PR #12", SINCE + timedelta(minutes=90), 30),
    ]
    found = _diagnosis(records, NOW)
    assert Counter(f.kind for f in found.findings) == {"merge-conflict-left": 1, "merge-red-ready-pr": 1}
    assert sorted(broken_rules(found)) == [
        ("PR #10", "conflict-left", 180),
        ("PR #11", "red-ready-pr", 180),
        ("PR #12", "red-ready-pr", 60),
    ]


def test_a_stall_that_ends_inside_the_window_counts_until_it_ended() -> None:
    """A stall open at the window's start is counted to its end, not to the window's."""
    records = [
        _stalled("red-ready-pr", "PR #11", SINCE - timedelta(minutes=30), 30),
        _unstalled("red-ready-pr", "PR #11", SINCE + timedelta(minutes=10)),
    ]
    assert broken_rules(_diagnosis(records, NOW)) == [("PR #11", "red-ready-pr", 70)]


def test_a_window_without_stalls_keeps_exactly_its_findings() -> None:
    """Criterion 3: with no stall record, or only stalls that had ended, nothing changes."""
    records = _trace()
    until = _drop(records)
    found = _diagnosis(records, until)
    assert [(f.kind, f.issues, f.minutes) for f in found.findings] == [("evidence-refused", (1512, 1543), 80)]
    assert found.steps[-1].note == "0 stall records, 0 merge-side causes"

    start = until - WINDOW
    ended = [
        _stalled("conflict-left", "PR #10", start - timedelta(minutes=60), 120),
        _unstalled("conflict-left", "PR #10", start - timedelta(minutes=5)),
    ]
    assert _diagnosis([*ended, *records], until) == found
