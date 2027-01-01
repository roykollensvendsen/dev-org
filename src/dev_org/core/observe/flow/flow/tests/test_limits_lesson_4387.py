"""Lesson issue #4387: six attempts ran to the engine's 1320 s on 25 December.

Issue #4312, issue #4327 and issue #4339 ran past the whole time, so the loop
gives each twice the time at once. Issue #4279, issue #4347 and issue #4358
ended between 90% of the time and the engine's stop: one such run is a near
miss (issue #3565), and a second in a row earns more time. A run that is late
again with more time asks the split step for a split. Each case is proved
against a trace the way the loop reads it.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.board.loop import limits
from dev_org.core.observe.flow.flow import diagnosis as flow_diagnosis
from dev_org.entries.commands.diagnose import read_trace
from dev_org.entries.commands.work import evidence_split
from dev_org.service.delivery import attempt_time

if TYPE_CHECKING:
    import pathlib

#: The durations the lesson's evidence names, by issue.
PAST_THE_TIME = {4312: 1467, 4327: 1747, 4339: 1551}
NEAR_THE_TIME = {4279: 1243, 4347: 1263, 4358: 1288}
BASE = limits.parse_limits('[limits]\nattempt_time = "22m"\n')


def _write_runs(trace: pathlib.Path, issue: int, durations: list[int]) -> None:
    """Write one unfinished attempt per duration, an hour apart, as trace lines."""
    lines: list[str] = []
    for n, duration in enumerate(durations):
        start = datetime(2026, 12, 25, 16, 0, tzinfo=UTC) + timedelta(hours=n)
        attempt = f"a-t-GH-{issue}-{n:012x}"
        payload = {"external_id": f"GH-{issue}", "pr_opened": True, "draft": True}
        end = (start + timedelta(seconds=duration)).isoformat()
        started = {"event_type": "delivery.started", "attempt_id": attempt, "occurred_at": start.isoformat()}
        ended = {
            "event_type": "delivery.ended",
            "attempt_id": attempt,
            "occurred_at": end,
            "payload": payload,
        }
        lines += [json.dumps(started), json.dumps(ended)]
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _next_time(tmp_path: pathlib.Path, issue: int, durations: list[int]) -> int:
    """The time the loop gives the issue's next attempt after ``durations``."""
    trace = tmp_path / f"follow-{issue}-{len(durations)}.jsonl"
    _write_runs(trace, issue, durations)
    assert flow_diagnosis.issue_durations(read_trace(trace), issue) == durations
    return attempt_time.for_issue(BASE, trace, f"GH-{issue}", read=read_trace)


def test_the_six_issues_that_ran_out_of_time_get_more_time(tmp_path: pathlib.Path) -> None:
    """Past the whole time doubles the next attempt; a near miss does once it repeats."""
    doubled = 2 * BASE.attempt_time_s
    for issue, duration in PAST_THE_TIME.items():
        assert _next_time(tmp_path, issue, [duration]) == doubled
    for issue, duration in NEAR_THE_TIME.items():
        assert _next_time(tmp_path, issue, [duration]) == BASE.attempt_time_s
        assert _next_time(tmp_path, issue, [duration, duration]) == doubled


def test_the_loop_asks_to_split_an_issue_that_keeps_running_to_its_time(tmp_path: pathlib.Path) -> None:
    """Issue #4279's late runs earn more time, and a late run with more time asks for a split."""
    trace = tmp_path / "follow.jsonl"
    _write_runs(trace, 4279, [1243, 1288])
    durations = flow_diagnosis.issue_durations(read_trace(trace), 4279)
    assert limits.keeps_running_to_time(durations, flow_diagnosis.DEFAULT_BUDGET_S)
    assert evidence_split.time_split_issues(BASE, ["4279"], trace) == ()
    _write_runs(trace, 4279, [1243, 1288, 2580])
    assert limits.time_verdict(BASE, [1243, 1288, 2580], judged_s=1320) == "split"
    assert evidence_split.time_split_issues(BASE, ["4279"], trace) == ("4279",)
