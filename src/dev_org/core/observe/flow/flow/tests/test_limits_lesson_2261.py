"""Lesson issue #2261: two attempts of issue #2229 ran to the engine's time.

Issue #2229 ran 1524 s, then 2647 s, against the diagnosis's 1320 s. The
loop must give the second attempt twice the time, and once that attempt runs
out as well, ask for a split instead of a third long try. These tests replay
the real durations through the same trace reading the loop uses.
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

_FIRST = ("a-t-GH-2229-3317accfc7ad", "2026-12-20T20:10:00+00:00", "2026-12-20T20:35:24+00:00")
_SECOND = ("a-t-GH-2229-b8df14f6da26", "2026-12-20T21:00:00+00:00", "2026-12-20T21:44:07+00:00")


def _trace(tmp_path: pathlib.Path, *attempts: tuple[str, str, str]) -> pathlib.Path:
    """A trace holding the given attempts of issue #2229."""
    trace = tmp_path / "follow.jsonl"
    lines = [line for attempt in attempts for line in attempt_events(2229, *attempt, pr=True)]
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return trace


def test_issue_2229_got_more_time_after_its_first_attempt_ran_out(tmp_path: pathlib.Path) -> None:
    """After 1524 s of 1320 s the loop doubles the next attempt's time, under the default time too."""
    trace = _trace(tmp_path, _FIRST)
    assert flow_diagnosis.issue_durations(read_trace(trace), 2229) == [1524]
    set_22m = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    assert attempt_time.for_issue(set_22m, trace, "GH-2229", read=read_trace) == 2 * 1320
    default = limits.parse_limits("")
    assert attempt_time.for_issue(default, trace, "GH-2229", read=read_trace) == 2 * default.attempt_time_s


def test_the_loop_asks_to_split_issue_2229_after_more_time_ran_out_too(tmp_path: pathlib.Path) -> None:
    """The second attempt ran 2647 s with more time, so the loop's split step asks for a split."""
    trace = _trace(tmp_path, _FIRST, _SECOND)
    assert flow_diagnosis.issue_durations(read_trace(trace), 2229) == [1524, 2647]
    base = limits.parse_limits("")
    assert limits.time_verdict(base, [1524, 2647], judged_s=1320) == "split"
    late = evidence_split.time_split_issues(base, ["2229"], trace)
    assert late == ("2229",)
    endings = evidence_split.with_time_outs({}, late)
    assert split_evidence.split_unfinished_reasons(endings["2229"])
