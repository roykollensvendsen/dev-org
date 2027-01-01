"""Lesson issue #4021: the first attempt of issue #3991 ran past its time.

Issue #3991 ran 1331 s against the diagnosis's 1320 s, so the engine stopped
it. The issue is still open, so its next attempt must start with more time,
and the loop must ask for a split only if it runs out again with that time.
These tests replay that moment through the delivery entry and the split step.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from tests.test_limits import _attempt_events
from tests.test_limits_lesson_3426 import _write, budgets

from dev_org.core.board.loop import limits
from dev_org.core.observe.flow.flow import diagnosis as flow_diagnosis
from dev_org.entries.commands.diagnose import read_trace
from dev_org.entries.commands.work import evidence_split
from dev_org.service.delivery import delivery_wiring
from dev_org.service.delivery.attempts import run

if TYPE_CHECKING:
    import pathlib

__all__ = ["budgets"]

#: The late attempt of issue #3991, inside the window the diagnosis measured.
_LATE = ("a-t-GH-3991-29c30f18fcb0", "2026-12-25T01:40:00+00:00", "2026-12-25T02:02:11+00:00")


def test_the_delivery_entry_gives_issue_3991_twice_the_time(
    budgets: list[object], tmp_path: pathlib.Path
) -> None:
    """The attempt after the late one starts with an hour; an issue with no late attempt keeps 30 minutes."""
    _write(tmp_path, _attempt_events(3991, *_LATE, pr=False))
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    assert run.run_delivery(delivery_wiring, args, external_id="GH-77") == 0
    assert run.run_delivery(delivery_wiring, args, external_id="GH-3991") == 0
    assert budgets == [1800, 3600]


def test_the_loop_notices_issue_3991_ran_to_its_time_and_splits_if_it_runs_out_again(
    tmp_path: pathlib.Path,
) -> None:
    """One late attempt asks for more time and no split; a second late one asks for a split."""
    default = limits.parse_limits("")
    ids = ["3991", "77"]
    late = _attempt_events(3991, *_LATE, pr=False)
    trace = _write(tmp_path, late)
    assert flow_diagnosis.issue_durations(read_trace(trace), 3991) == [1331]
    assert limits.keeps_running_to_time([1331], flow_diagnosis.DEFAULT_BUDGET_S)
    assert limits.time_verdict(default, [1331], judged_s=flow_diagnosis.DEFAULT_BUDGET_S) == "more"
    assert evidence_split.time_split_issues(default, ids, trace) == ()

    again = _attempt_events(
        3991, "a-again", "2026-12-25T03:00:00+00:00", "2026-12-25T04:02:00+00:00", pr=False
    )
    trace = _write(tmp_path, [*late, *again])
    assert evidence_split.time_split_issues(default, ids, trace) == ("3991",)
