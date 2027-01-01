"""Lesson issue #3565: the attempt of issue #3550 ran to its time, unseen.

Issue #3550 ran 1316 s against the diagnosis's 1320 s: the engine stopped it
four seconds before the whole time, so the loop's rule of "at or past the whole
time" missed it and the next attempt would have started with the same time.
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

#: The late attempt of issue #3550: 21 minutes 56 seconds, 1316 s.
_LATE = ("a-t-GH-3550-d3185e30fa54", "2026-12-23T23:00:00+00:00", "2026-12-23T23:21:56+00:00")


def test_the_loop_notices_an_attempt_the_engine_stopped_just_short_of_its_time() -> None:
    """1316 s of 1320 s is the engine's stop; 1311 s alone is still a near miss, and a tiny time is safe."""
    assert limits.keeps_running_to_time([1316], 1320)
    assert limits.keeps_running_to_time([1315], 1320)
    assert not limits.keeps_running_to_time([1311], 1320)
    assert not limits.keeps_running_to_time([1316, 300], 1320)
    assert not limits.keeps_running_to_time([1], 5)


def test_the_delivery_entry_gives_issue_3550_twice_the_time(
    budgets: list[object], tmp_path: pathlib.Path
) -> None:
    """The attempt after the late one starts with an hour; an issue with no late attempt keeps 30 minutes."""
    _write(tmp_path, _attempt_events(3550, *_LATE, pr=False))
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    assert run.run_delivery(delivery_wiring, args, external_id="GH-77") == 0
    assert run.run_delivery(delivery_wiring, args, external_id="GH-3550") == 0
    assert budgets == [1800, 3600]


def test_the_loop_splits_issue_3550_only_if_it_runs_out_again_with_more_time(
    tmp_path: pathlib.Path,
) -> None:
    """One late attempt asks for more time and no split; a second late one asks for a split."""
    default = limits.parse_limits("")
    ids = ["3550", "77"]
    late = _attempt_events(3550, *_LATE, pr=False)
    trace = _write(tmp_path, late)
    assert flow_diagnosis.issue_durations(read_trace(trace), 3550) == [1316]
    assert limits.time_verdict(default, [1316], judged_s=flow_diagnosis.DEFAULT_BUDGET_S) == "more"
    assert evidence_split.time_split_issues(default, ids, trace) == ()

    again = _attempt_events(
        3550, "a-again", "2026-12-24T08:00:00+00:00", "2026-12-24T09:00:00+00:00", pr=False
    )
    trace = _write(tmp_path, [*late, *again])
    assert evidence_split.time_split_issues(default, ids, trace) == ("3550",)
