"""Lesson issue #2624: an attempt of issue #2542 ran to the engine's time.

Issue #2542 ran 1307 s, just inside the diagnosis's 1320 s, then 1422 s, then
3086 s with twice the time. One near miss is chance, so the loop must act on
the second late run, and ask for a split after the third. These tests replay
the real moments through the same trace reading the loop uses.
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

_FIRST = ("a-t-GH-2542-b161b6a85584", "2026-12-21T19:48:56+00:00", "2026-12-21T20:10:43+00:00")
_SECOND = ("a-t-GH-2542-05260b86fae0", "2026-12-21T20:29:45+00:00", "2026-12-21T20:53:27+00:00")
_THIRD = ("a-t-GH-2542-0378daf56f10", "2026-12-21T21:37:48+00:00", "2026-12-21T22:29:14+00:00")


def _trace(tmp_path: pathlib.Path, *attempts: tuple[str, str, str]) -> pathlib.Path:
    """A trace holding the given attempts of issue #2542."""
    trace = tmp_path / "follow.jsonl"
    lines = [line for attempt in attempts for line in attempt_events(2542, *attempt, pr=True)]
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return trace


def test_issue_2542_gets_more_time_once_it_keeps_running_to_its_time(tmp_path: pathlib.Path) -> None:
    """After 1307 s the time stays as set; after 1422 s as well, the next attempt gets twice the time."""
    default = limits.parse_limits("")
    once = _trace(tmp_path, _FIRST)
    assert flow_diagnosis.issue_durations(read_trace(once), 2542) == [1307]
    assert attempt_time.for_issue(default, once, "GH-2542", read=read_trace) == default.attempt_time_s
    twice = _trace(tmp_path, _FIRST, _SECOND)
    assert flow_diagnosis.issue_durations(read_trace(twice), 2542) == [1307, 1422]
    assert attempt_time.for_issue(default, twice, "GH-2542", read=read_trace) == 2 * default.attempt_time_s
    assert evidence_split.time_split_issues(default, ["2542"], twice) == ()


def test_the_loop_notices_issue_2542_ran_out_with_more_time_too(tmp_path: pathlib.Path) -> None:
    """The third attempt ran 3086 s with twice the time, so the loop's split step asks for a split."""
    trace = _trace(tmp_path, _FIRST, _SECOND, _THIRD)
    assert flow_diagnosis.issue_durations(read_trace(trace), 2542) == [1307, 1422, 3086]
    late = evidence_split.time_split_issues(limits.parse_limits(""), ["2542"], trace)
    assert late == ("2542",)
    assert split_evidence.split_unfinished_reasons(evidence_split.with_time_outs({}, late)["2542"])
