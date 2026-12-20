"""Lessons where an issue's attempts ran to the engine's time (issue #1943).

``tests/test_limits.py`` is at its size limit, so each new lesson that the
loop's time rule must catch is proved here, against a trace the way the loop
reads it: the next attempt's time, and the split step's request.
"""

from __future__ import annotations

import itertools
import json
from typing import TYPE_CHECKING

from dev_org import attempt_time
from dev_org.commands import evidence_split
from dev_org.commands.diagnose import read_trace
from dev_org.core import flow_diagnosis, limits, split_evidence

if TYPE_CHECKING:
    import pathlib


def _attempt_events(issue: int, attempt: str, start: str, end: str, *, pr: bool) -> list[str]:
    """A started attempt and its end, as two trace lines."""
    started = {"event_type": "delivery.started", "attempt_id": attempt, "occurred_at": start}
    payload = {"external_id": f"GH-{issue}", "pr_opened": pr, "draft": pr}
    ended = {"event_type": "delivery.ended", "attempt_id": attempt, "occurred_at": end, "payload": payload}
    return [json.dumps(started), json.dumps(ended)]


def test_the_loop_split_step_asks_to_split_issue_1786_after_two_late_runs(tmp_path: pathlib.Path) -> None:
    """Issue #1786 ran 3065 s, then 1426 s with twice the time, so the loop asks for a split."""
    trace = tmp_path / "follow.jsonl"
    first, second = "a-t-GH-1786-413aed794870", "a-t-GH-1786-d4750ae1d5eb"
    lines = [
        *_attempt_events(1786, first, "2026-12-19T12:30:00+00:00", "2026-12-19T13:21:05+00:00", pr=False),
        *_attempt_events(1786, second, "2026-12-19T14:00:00+00:00", "2026-12-19T14:23:46+00:00", pr=False),
    ]
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    durations = flow_diagnosis.issue_durations(read_trace(trace), 1786)
    assert durations == [3065, 1426]
    base = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    # The first run went past its whole time, so the second got twice the time.
    assert attempt_time.for_issue(base, trace, "GH-1786") == 2 * 1320
    assert limits.time_verdict(base, durations[:1], judged_s=1320) == "more"
    # Either order of the two late runs reaches a split, not a third long attempt.
    for order in itertools.permutations(durations):
        assert limits.time_verdict(base, list(order), judged_s=1320) == "split"
    late = evidence_split.time_split_issues(base, ["1786"], trace)
    assert late == ("1786",)
    assert split_evidence.split_unfinished_reasons(evidence_split.with_time_outs({}, late)["1786"])


def test_the_loop_gives_issue_1946_more_time_after_it_ran_1381_s(tmp_path: pathlib.Path) -> None:
    """Issue #1946 ran 1381 s of 1320 s (lesson issue #1973): twice the time next, a late rerun a split."""
    trace = tmp_path / "follow.jsonl"
    first, second = "a-t-GH-1946-766ec040f0e1", "a-t-GH-1946-0f1e2d3c4b5a"
    lines = _attempt_events(1946, first, "2026-12-19T21:00:00+00:00", "2026-12-19T21:23:01+00:00", pr=False)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    durations = flow_diagnosis.issue_durations(read_trace(trace), 1946)
    assert durations == [1381]
    assert limits.keeps_running_to_time(durations, flow_diagnosis.DEFAULT_BUDGET_S)
    for base in (limits.parse_limits('[limits]\nattempt_time = "22m"\n'), limits.parse_limits("")):
        assert attempt_time.for_issue(base, trace, "GH-1946") == 2 * base.attempt_time_s
        assert limits.time_verdict(base, durations, judged_s=flow_diagnosis.DEFAULT_BUDGET_S) == "more"
        assert evidence_split.time_split_issues(base, ["1946"], trace) == ()
    lines += _attempt_events(1946, second, "2026-12-20T08:00:00+00:00", "2026-12-20T08:25:00+00:00", pr=False)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert evidence_split.time_split_issues(limits.parse_limits(""), ["1946"], trace) == ("1946",)


def test_the_loop_gives_issue_1698_more_time_after_it_ran_1864_s(tmp_path: pathlib.Path) -> None:
    """Issue #1698 ran 1864 s of 1320 s (lesson issue #2081): twice the time next, a late rerun a split."""
    trace = tmp_path / "follow.jsonl"
    first, second = "a-t-GH-1698-6afd8600c6f6", "a-t-GH-1698-1b2c3d4e5f60"
    lines = _attempt_events(1698, first, "2026-12-20T05:00:00+00:00", "2026-12-20T05:31:04+00:00", pr=False)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    durations = flow_diagnosis.issue_durations(read_trace(trace), 1698)
    assert durations == [1864]
    # One run past the whole time is enough for the loop to notice it.
    assert limits.keeps_running_to_time(durations, flow_diagnosis.DEFAULT_BUDGET_S)
    for base in (limits.parse_limits('[limits]\nattempt_time = "22m"\n'), limits.parse_limits("")):
        assert attempt_time.for_issue(base, trace, "GH-1698") == 2 * base.attempt_time_s
        assert limits.time_verdict(base, durations, judged_s=flow_diagnosis.DEFAULT_BUDGET_S) == "more"
        assert evidence_split.time_split_issues(base, ["1698"], trace) == ()
    lines += _attempt_events(1698, second, "2026-12-20T09:00:00+00:00", "2026-12-20T09:45:00+00:00", pr=False)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert evidence_split.time_split_issues(limits.parse_limits(""), ["1698"], trace) == ("1698",)
