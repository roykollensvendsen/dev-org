"""Lesson issue #4537: one attempt of issue #3878 ran 2020 s of the engine's 1320 s.

An attempt that runs past its whole time was stopped by the engine, so the
loop gives the issue's next attempt twice the time at once. Should that
attempt run late again, the split step asks for a split instead of a third
long run. Both answers are proved against a trace the way the loop reads it.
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

#: The issue and the duration the lesson's evidence names.
ISSUE = 3878
LATE_S = 2020
SET_TIMES = (limits.parse_limits('[limits]\nattempt_time = "22m"\n'), limits.parse_limits(""))


def _write_runs(trace: pathlib.Path, durations: list[int]) -> None:
    """Write one unfinished attempt of issue #3878 per duration, an hour apart."""
    lines: list[str] = []
    for n, duration in enumerate(durations):
        start = datetime(2026, 12, 25, 10, 0, tzinfo=UTC) + timedelta(hours=n)
        attempt = f"a-t-GH-{ISSUE}-{n:012x}"
        payload = {"external_id": f"GH-{ISSUE}", "pr_opened": False, "draft": False}
        end = (start + timedelta(seconds=duration)).isoformat()
        started = {"event_type": "delivery.started", "attempt_id": attempt, "occurred_at": start.isoformat()}
        ended: dict[str, object] = {"event_type": "delivery.ended", "attempt_id": attempt, "occurred_at": end}
        ended["payload"] = payload
        lines += [json.dumps(started), json.dumps(ended)]
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_issue_3878_gets_twice_the_time_after_it_ran_2020_s(tmp_path: pathlib.Path) -> None:
    """The loop notices the one run past the whole time and doubles the next attempt's time."""
    trace = tmp_path / "follow.jsonl"
    _write_runs(trace, [LATE_S])
    durations = flow_diagnosis.issue_durations(read_trace(trace), ISSUE)
    assert durations == [LATE_S]
    assert limits.keeps_running_to_time(durations, flow_diagnosis.DEFAULT_BUDGET_S)
    for base in SET_TIMES:
        assert attempt_time.for_issue(base, trace, f"GH-{ISSUE}", read=read_trace) == 2 * base.attempt_time_s
        assert evidence_split.time_split_issues(base, [str(ISSUE)], trace) == ()


def test_issue_3878_is_split_when_it_runs_late_again_with_more_time(tmp_path: pathlib.Path) -> None:
    """A second late run, after the time was doubled, makes the split step ask for a split."""
    trace = tmp_path / "follow.jsonl"
    _write_runs(trace, [LATE_S, 2 * LATE_S])
    for base in SET_TIMES:
        assert limits.time_verdict(base, [LATE_S, 2 * LATE_S], judged_s=1320) == "split"
        assert evidence_split.time_split_issues(base, [str(ISSUE)], trace) == (str(ISSUE),)
