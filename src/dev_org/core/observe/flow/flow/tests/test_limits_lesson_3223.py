"""Lesson issue #3223: three attempts of issue #3165 ran to the engine's time.

Issue #3165 ran 1818 s, then 1658 s, then 2988 s against the diagnosis's
1320 s. The first run past its whole time must give the next attempt twice
the time, and a late run with that time must ask for a split instead of a
fourth long attempt. These tests replay the real moments through the same
trace reading the loop uses.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.board.loop import limits
from dev_org.core.observe.flow.flow import diagnosis as flow_diagnosis
from dev_org.core.observe.flow.flow.tests.attempt_trace import attempt_events
from dev_org.core.plan.groom import split_evidence
from dev_org.entries.commands.diagnose import read_trace
from dev_org.entries.commands.work import evidence_split
from dev_org.service.delivery import attempt_time

if TYPE_CHECKING:
    import pathlib

_FIRST = ("a-t-GH-3165-6317a1147ddc", "2026-12-23T02:00:00+00:00", "2026-12-23T02:30:18+00:00")
_SECOND = ("a-t-GH-3165-64f541a4e885", "2026-12-23T03:00:00+00:00", "2026-12-23T03:27:38+00:00")
_THIRD = ("a-t-GH-3165-77efb9b1f8b2", "2026-12-23T04:00:00+00:00", "2026-12-23T04:49:48+00:00")
_SET_TIMES = (limits.parse_limits('[limits]\nattempt_time = "22m"\n'), limits.parse_limits(""))


def _trace(tmp_path: pathlib.Path, *attempts: tuple[str, str, str]) -> pathlib.Path:
    """A trace holding the given attempts of issue #3165."""
    trace = tmp_path / "follow.jsonl"
    lines = [line for attempt in attempts for line in attempt_events(3165, *attempt, pr=False)]
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return trace


def test_the_loop_notices_issue_3165_ran_past_its_time_and_gives_more(tmp_path: pathlib.Path) -> None:
    """After 1818 s of 1320 s the delivery start doubles the next attempt's time, and waits to split."""
    trace = _trace(tmp_path, _FIRST)
    assert flow_diagnosis.issue_durations(read_trace(trace), 3165) == [1818]
    for base in _SET_TIMES:
        assert attempt_time.for_issue(base, trace, "GH-3165", read=read_trace) == 2 * base.attempt_time_s
        assert limits.time_verdict(base, [1818], judged_s=1320) == "more"
        assert evidence_split.time_split_issues(base, ["3165"], trace) == ()


def test_the_loop_split_step_asks_to_split_issue_3165_after_late_runs(tmp_path: pathlib.Path) -> None:
    """With twice the time issue #3165 ran 1658 s and 2988 s again, so the loop asks for a split."""
    trace = _trace(tmp_path, _FIRST, _SECOND, _THIRD)
    durations = flow_diagnosis.issue_durations(read_trace(trace), 3165)
    assert durations == [1818, 1658, 2988]
    for base in _SET_TIMES:
        assert limits.time_verdict(base, durations[:2], judged_s=1320) == "split"
        late = evidence_split.time_split_issues(base, ["3165", "77"], trace)
        assert late == ("3165",)
        assert split_evidence.split_unfinished_reasons(evidence_split.with_time_outs({}, late)["3165"])
