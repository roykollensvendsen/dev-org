"""Lesson issue #2333: one attempt of issue #2281 ran to the engine's time.

Issue #2281 ran 1391 s against the diagnosis's 1320 s, only a few percent
over. The loop must still notice it, give the next attempt twice the time,
and ask for a split if that attempt runs out as well. These tests replay the
real duration through the same trace reading the loop uses.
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

_FIRST = ("a-t-GH-2281-aacdbe894916", "2026-12-21T05:14:50+00:00", "2026-12-21T05:38:01+00:00")
_SECOND = ("a-t-GH-2281-0f1e2d3c4b5a", "2026-12-21T06:00:00+00:00", "2026-12-21T06:40:00+00:00")


def _trace(tmp_path: pathlib.Path, *attempts: tuple[str, str, str]) -> pathlib.Path:
    """A trace holding the given attempts of issue #2281."""
    trace = tmp_path / "follow.jsonl"
    lines = [line for attempt in attempts for line in attempt_events(2281, *attempt, pr=True)]
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return trace


def test_the_loop_notices_issue_2281_ran_just_past_its_time() -> None:
    """One attempt of 1391 s against 1320 s is enough for the loop to act on its own."""
    assert limits.keeps_running_to_time([1391], 1320)
    base = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    assert limits.time_verdict(base, [1391], judged_s=1320) == "more"


def test_issue_2281_gets_more_time_after_its_attempt_ran_out(tmp_path: pathlib.Path) -> None:
    """After 1391 s of 1320 s the delivery start doubles the next attempt's time, under the default too."""
    trace = _trace(tmp_path, _FIRST)
    assert flow_diagnosis.issue_durations(read_trace(trace), 2281) == [1391]
    set_22m = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    assert attempt_time.for_issue(set_22m, trace, "GH-2281", read=read_trace) == 2 * 1320
    default = limits.parse_limits("")
    assert attempt_time.for_issue(default, trace, "GH-2281", read=read_trace) == 2 * default.attempt_time_s
    assert evidence_split.time_split_issues(default, ["2281"], trace) == ()


def test_the_loop_asks_to_split_issue_2281_if_more_time_runs_out_too(tmp_path: pathlib.Path) -> None:
    """Should the attempt with twice the time run late again, the loop's split step asks for a split."""
    trace = _trace(tmp_path, _FIRST, _SECOND)
    assert flow_diagnosis.issue_durations(read_trace(trace), 2281) == [1391, 2400]
    late = evidence_split.time_split_issues(limits.parse_limits(""), ["2281"], trace)
    assert late == ("2281",)
    assert split_evidence.split_unfinished_reasons(evidence_split.with_time_outs({}, late)["2281"])
