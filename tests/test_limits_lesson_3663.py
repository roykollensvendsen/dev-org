"""Lesson issue #3663: the attempt of issue #3625 ran close to its time.

Issue #3625 ran 1255 s against the diagnosis's 1320 s, once. One late attempt
is chance, so its next attempt keeps the set time; a second late attempt in a
row gets twice the time, and running out again with that time asks for a split.
These tests replay that sequence through the delivery entry and the split step.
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

#: The late attempt of issue #3625: 20 minutes 55 seconds, 1255 s.
_LATE = ("a-t-GH-3625-3e508afaaf65", "2026-12-24T08:00:00+00:00", "2026-12-24T08:20:55+00:00")
#: A second attempt that runs as late again.
_AGAIN = ("a-again", "2026-12-24T09:00:00+00:00", "2026-12-24T09:20:55+00:00")
#: A third attempt that runs out of the doubled time too.
_THIRD = ("a-third", "2026-12-24T10:00:00+00:00", "2026-12-24T11:00:00+00:00")


def test_the_loop_notices_issue_3625_once_it_keeps_running_to_its_time() -> None:
    """1255 s once is chance; twice in a row is the pattern; out of time again with more is a split."""
    default = limits.parse_limits("")
    judged = flow_diagnosis.DEFAULT_BUDGET_S
    assert not limits.keeps_running_to_time([1255], judged)
    assert limits.keeps_running_to_time([1255, 1255], judged)
    assert limits.time_verdict(default, [1255], judged_s=judged) == "set"
    assert limits.time_verdict(default, [1255, 1255], judged_s=judged) == "more"
    assert limits.time_verdict(default, [1255, 1255, 3600], judged_s=judged) == "split"


def test_the_delivery_entry_gives_issue_3625_more_time_after_a_second_late_run(
    budgets: list[object], tmp_path: pathlib.Path
) -> None:
    """The real delivery entry starts the third attempt with an hour, after 30 minutes for the second."""
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    _write(tmp_path, _attempt_events(3625, *_LATE, pr=False))
    assert run.run_delivery(delivery_wiring, args, external_id="GH-3625") == 0
    _write(tmp_path, [*_attempt_events(3625, *_LATE, pr=False), *_attempt_events(3625, *_AGAIN, pr=False)])
    assert run.run_delivery(delivery_wiring, args, external_id="GH-3625") == 0
    assert budgets == [1800, 3600]


def test_the_loop_split_step_asks_to_split_issue_3625_after_more_time_failed(tmp_path: pathlib.Path) -> None:
    """Two late attempts ask for no split yet; a third out of the doubled time does."""
    default = limits.parse_limits("")
    ids = ["3625", "77"]
    lines = [*_attempt_events(3625, *_LATE, pr=False), *_attempt_events(3625, *_AGAIN, pr=False)]
    trace = _write(tmp_path, lines)
    assert flow_diagnosis.issue_durations(read_trace(trace), 3625) == [1255, 1255]
    assert evidence_split.time_split_issues(default, ids, trace) == ()
    trace = _write(tmp_path, [*lines, *_attempt_events(3625, *_THIRD, pr=False)])
    assert evidence_split.time_split_issues(default, ids, trace) == ("3625",)
