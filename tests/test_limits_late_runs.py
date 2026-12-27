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
from dev_org.core import limits, split_evidence
from dev_org.core.flow import diagnosis as flow_diagnosis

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
    assert attempt_time.for_issue(base, trace, "GH-1786", read=read_trace) == 2 * 1320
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
        assert attempt_time.for_issue(base, trace, "GH-1946", read=read_trace) == 2 * base.attempt_time_s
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
    assert limits.keeps_running_to_time(durations, flow_diagnosis.DEFAULT_BUDGET_S)
    for base in (limits.parse_limits('[limits]\nattempt_time = "22m"\n'), limits.parse_limits("")):
        assert attempt_time.for_issue(base, trace, "GH-1698", read=read_trace) == 2 * base.attempt_time_s
        assert limits.time_verdict(base, durations, judged_s=flow_diagnosis.DEFAULT_BUDGET_S) == "more"
        assert evidence_split.time_split_issues(base, ["1698"], trace) == ()
    lines += _attempt_events(1698, second, "2026-12-20T09:00:00+00:00", "2026-12-20T09:24:00+00:00", pr=False)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert evidence_split.time_split_issues(limits.parse_limits(""), ["1698"], trace) == ("1698",)


def test_the_loop_gives_issue_1699_more_time_after_two_late_runs(tmp_path: pathlib.Path) -> None:
    """Issue #1699 ran 1243 s of 1320 s (lesson issue #2109): a second late run doubles the time."""
    trace = tmp_path / "follow.jsonl"
    first, second = "a-t-GH-1699-b0f9a241d872", "a-t-GH-1699-2c3d4e5f6071"
    lines = _attempt_events(1699, first, "2026-12-20T06:00:00+00:00", "2026-12-20T06:20:43+00:00", pr=False)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    budget = flow_diagnosis.DEFAULT_BUDGET_S
    assert flow_diagnosis.issue_durations(read_trace(trace), 1699) == [1243]
    bases = (limits.parse_limits('[limits]\nattempt_time = "22m"\n'), limits.parse_limits(""))
    # One run at 94 percent of its time is chance: the next attempt keeps the set time.
    for base in bases:
        assert attempt_time.for_issue(base, trace, "GH-1699", read=read_trace) == base.attempt_time_s
    lines += _attempt_events(1699, second, "2026-12-20T10:00:00+00:00", "2026-12-20T10:20:30+00:00", pr=False)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    durations = flow_diagnosis.issue_durations(read_trace(trace), 1699)
    assert durations == [1243, 1230]
    # The second late run in a row is the pattern: the loop notices it and doubles the time.
    assert limits.keeps_running_to_time(durations, budget)
    for base in bases:
        assert attempt_time.for_issue(base, trace, "GH-1699", read=read_trace) == 2 * base.attempt_time_s
        assert limits.time_verdict(base, durations, judged_s=budget) == "more"
        assert evidence_split.time_split_issues(base, ["1699"], trace) == ()
    # A third late run, with twice the time, asks the split step for a split.
    lines += _attempt_events(
        1699, "a-t-GH-1699-3d4e5f607182", "2026-12-20T12:00:00+00:00", "2026-12-20T12:40:00+00:00", pr=False
    )
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert evidence_split.time_split_issues(limits.parse_limits(""), ["1699"], trace) == ("1699",)


#: The ten attempts lesson issue #2171 found running to the engine's time, by issue.
_LESSON_2171_S = {
    1699: 3508,
    1701: 1597,
    1702: 1306,
    2045: 1382,
    2115: 3200,
    2134: 1195,
    2141: 1333,
    2142: 1602,
    2144: 1395,
    2147: 1585,
}


def test_the_loop_notices_each_issue_of_lesson_2171_and_splits_a_late_rerun(tmp_path: pathlib.Path) -> None:
    """Each issue of lesson issue #2171 gets twice the time once noticed, and a late rerun is split."""
    trace = tmp_path / "follow.jsonl"
    base = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    budget = flow_diagnosis.DEFAULT_BUDGET_S
    for ran_s in _LESSON_2171_S.values():
        # The run is noticed at once when it passed its whole time, else on a second late run.
        assert limits.keeps_running_to_time([ran_s], budget) == (ran_s >= budget)
        noticed = [ran_s] if ran_s >= budget else [ran_s, ran_s]
        assert limits.keeps_running_to_time(noticed, budget)
        assert limits.time_verdict(base, noticed, judged_s=budget) == "more"
        assert limits.time_verdict(base, [*noticed, 2 * budget], judged_s=budget) == "split"
    # Issue #1699 ran 1243 s and 1230 s, then 3508 s with twice the time: the split step asks for a split.
    lines: list[str] = []
    for n, (start, end) in enumerate(
        (("06:00:00", "06:20:43"), ("10:00:00", "10:20:30"), ("11:00:00", "11:58:28")), start=1
    ):
        lines += _attempt_events(
            1699, f"a-t-GH-1699-b{n}", f"2026-12-20T{start}+00:00", f"2026-12-20T{end}+00:00", pr=False
        )
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert flow_diagnosis.issue_durations(read_trace(trace), 1699) == [1243, 1230, 3508]
    assert evidence_split.time_split_issues(base, ["1699"], trace) == ("1699",)


def test_the_loop_gives_issue_2181_more_time_after_it_ran_1635_s(tmp_path: pathlib.Path) -> None:
    """Issue #2181 ran 1311 s, then 1635 s of 1320 s (lesson issue #2206): more time next, then a split."""
    trace = tmp_path / "follow.jsonl"
    first, second = "a-t-GH-2181-802700ef52e6", "a-t-GH-2181-f08a3d305087"
    budget = flow_diagnosis.DEFAULT_BUDGET_S
    bases = (limits.parse_limits('[limits]\nattempt_time = "22m"\n'), limits.parse_limits(""))
    lines = _attempt_events(2181, first, "2026-12-20T15:00:00+00:00", "2026-12-20T15:21:51+00:00", pr=False)
    lines += _attempt_events(2181, second, "2026-12-20T16:00:00+00:00", "2026-12-20T16:27:15+00:00", pr=False)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    durations = flow_diagnosis.issue_durations(read_trace(trace), 2181)
    assert durations == [1311, 1635]
    # The second run went past its whole time: the loop notices and doubles the next attempt's time.
    assert limits.keeps_running_to_time(durations, budget)
    for base in bases:
        assert attempt_time.for_issue(base, trace, "GH-2181", read=read_trace) == 2 * base.attempt_time_s
        assert limits.time_verdict(base, durations, judged_s=budget) == "more"
        assert evidence_split.time_split_issues(base, ["2181"], trace) == ()
    # A third late run, with twice the time, asks the split step for a split.
    lines += _attempt_events(
        2181, "a-t-GH-2181-4e5f60718293", "2026-12-20T18:00:00+00:00", "2026-12-20T18:45:00+00:00", pr=False
    )
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert evidence_split.time_split_issues(limits.parse_limits(""), ["2181"], trace) == ("2181",)
