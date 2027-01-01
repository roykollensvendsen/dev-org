"""Lesson issue #4228: the attempt of issue #4200 ran close to its time.

Issue #4200 ran 1195 s against the diagnosis's 1320 s, once, and ended without
being stopped by the engine. One late attempt is chance, so its next attempt
keeps the set time; a second late attempt in a row gets twice the time, and
running out again with that time asks for a split. The loop already has these
rules (issue #1478, issue #1723), so this lesson needs no new one. These tests
start from this lesson's own window and evidence and replay the sequence
through the delivery entry and the split step.
"""

from __future__ import annotations

import argparse
from datetime import datetime
from typing import TYPE_CHECKING

from tests.test_limits_lesson_3426 import _write, budgets

from dev_org.core.board.loop import limits
from dev_org.core.observe.flow.flow import diagnosis as flow_diagnosis
from dev_org.core.observe.flow.flow.tests.attempt_trace import attempt_events as _attempt_events
from dev_org.entries.commands.diagnose import read_trace
from dev_org.entries.commands.work import evidence_split
from dev_org.service.delivery import delivery_wiring
from dev_org.service.delivery.attempts import run

if TYPE_CHECKING:
    import pathlib

__all__ = ["budgets"]

#: The late attempt of issue #4200: 19 minutes 55 seconds, 1195 s.
_LATE = ("a-t-GH-4200-f26336a46a88", "2026-12-25T11:40:00+00:00", "2026-12-25T11:59:55+00:00")
#: A second attempt that runs as late again.
_AGAIN = ("a-again", "2026-12-25T13:00:00+00:00", "2026-12-25T13:19:55+00:00")
#: A third attempt that runs out of the doubled time too.
_THIRD = ("a-third", "2026-12-25T14:00:00+00:00", "2026-12-25T15:00:00+00:00")
#: The window the lesson's diagnosis measured.
_SINCE = datetime.fromisoformat("2026-12-25T11:29:36.074447+00:00")
_UNTIL = datetime.fromisoformat("2026-12-25T12:31:21.242354+00:00")


def test_the_flow_diagnosis_finds_lesson_4228s_evidence_in_its_window(tmp_path: pathlib.Path) -> None:
    """Over the lesson's window the diagnosis names issue #4200 with the lesson's exact evidence."""
    records = read_trace(_write(tmp_path, _attempt_events(4200, *_LATE, pr=False)))
    found = flow_diagnosis.diagnose(records, since=_SINCE, until=_UNTIL).findings
    late = [finding for finding in found if finding.kind == "ran-out-of-time"]
    assert len(late) == 1
    assert late[0].issues == (4200,)
    assert late[0].evidence == {"count": 1, "budget_s": 1320, "durations_s": {_LATE[0]: 1195}}


def test_the_loop_notices_issue_4200_once_it_keeps_running_to_its_time() -> None:
    """1195 s once is chance; twice in a row is the pattern; out of time again with more is a split."""
    default = limits.parse_limits("")
    judged = flow_diagnosis.DEFAULT_BUDGET_S
    assert not limits.keeps_running_to_time([1195], judged)
    assert limits.keeps_running_to_time([1195, 1195], judged)
    assert limits.time_verdict(default, [1195], judged_s=judged) == "set"
    assert limits.time_verdict(default, [1195, 1195], judged_s=judged) == "more"
    assert limits.time_verdict(default, [1195, 1195, 3600], judged_s=judged) == "split"


def test_the_delivery_entry_gives_issue_4200_more_time_after_a_second_late_run(
    budgets: list[object], tmp_path: pathlib.Path
) -> None:
    """The real delivery entry starts the third attempt with an hour, after 30 minutes for the second."""
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    _write(tmp_path, _attempt_events(4200, *_LATE, pr=False))
    assert run.run_delivery(delivery_wiring, args, external_id="GH-4200") == 0
    _write(tmp_path, [*_attempt_events(4200, *_LATE, pr=False), *_attempt_events(4200, *_AGAIN, pr=False)])
    assert run.run_delivery(delivery_wiring, args, external_id="GH-4200") == 0
    assert budgets == [1800, 3600]


def test_issue_4200_today_keeps_the_30_minutes_its_late_run_fitted_in(
    budgets: list[object], tmp_path: pathlib.Path
) -> None:
    """With only the lesson's one run of 1195 s, issue #4200 is not split and keeps 1800 s."""
    trace = _write(tmp_path, _attempt_events(4200, *_LATE, pr=False))
    assert evidence_split.time_split_issues(limits.parse_limits(""), ["4200"], trace) == ()
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    assert run.run_delivery(delivery_wiring, args, external_id="GH-4200") == 0
    assert budgets == [1800]


def test_the_loop_split_step_asks_to_split_issue_4200_after_more_time_failed(tmp_path: pathlib.Path) -> None:
    """Two late attempts ask for no split yet; a third out of the doubled time does."""
    default = limits.parse_limits("")
    ids = ["4200", "77"]
    lines = [*_attempt_events(4200, *_LATE, pr=False), *_attempt_events(4200, *_AGAIN, pr=False)]
    trace = _write(tmp_path, lines)
    assert flow_diagnosis.issue_durations(read_trace(trace), 4200) == [1195, 1195]
    assert evidence_split.time_split_issues(default, ids, trace) == ()
    trace = _write(tmp_path, [*lines, *_attempt_events(4200, *_THIRD, pr=False)])
    assert evidence_split.time_split_issues(default, ids, trace) == ("4200",)
