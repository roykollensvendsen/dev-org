"""Lesson issue #4343: an attempt of issue #4260 ran 1664 s against 1320 s.

The engine stopped the attempt past its whole time. The loop already gives an
issue that ran past its whole time twice the time on its next attempt (issue
#1570), and splits it when it runs late again with that time (issue #1723), so
this lesson needs no new rule. These tests start from this lesson's own window
and evidence: the diagnosis finds exactly that attempt, and every issue it
names starts its next attempt with twice the time, through the real delivery
entry.
"""

from __future__ import annotations

import argparse
from datetime import datetime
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

#: The late attempt of issue #4260: 27 minutes 44 seconds, 1664 s.
_LATE = ("a-t-GH-4260-035af308b776", "2026-12-25T15:00:00+00:00", "2026-12-25T15:27:44+00:00")
#: A second late attempt, with twice the time, that would make the issue a split.
_AGAIN = ("a-t-GH-4260-0a1b2c3d4e5f", "2026-12-25T16:00:00+00:00", "2026-12-25T16:45:00+00:00")
#: The window the lesson's diagnosis measured.
_SINCE = datetime.fromisoformat("2026-12-25T14:43:12.345760+00:00")
_UNTIL = datetime.fromisoformat("2026-12-25T16:34:36.987661+00:00")


def test_the_flow_diagnosis_finds_lesson_4343s_evidence_in_its_window(tmp_path: pathlib.Path) -> None:
    """Over the lesson's window the diagnosis names issue #4260 with the lesson's exact evidence."""
    records = read_trace(_write(tmp_path, _attempt_events(4260, *_LATE, pr=False)))
    found = flow_diagnosis.diagnose(records, since=_SINCE, until=_UNTIL).findings
    late = [finding for finding in found if finding.kind == "ran-out-of-time"]
    assert len(late) == 1
    assert late[0].issues == (4260,)
    assert late[0].evidence == {"count": 1, "budget_s": 1320, "durations_s": {_LATE[0]: 1664}}


def test_the_loop_notices_issue_4260s_attempt_that_ran_to_its_time() -> None:
    """One attempt past the whole time is enough; late again with twice the time, it is a split."""
    base = limits.parse_limits('[limits]\nattempt_time = "30m"\n')
    assert limits.keeps_running_to_time([1664], 1320)
    assert limits.time_verdict(base, [1664], judged_s=1320) == "more"
    assert limits.time_verdict(base, [1664, 2700], judged_s=1320) == "split"


def test_every_issue_lesson_4343_names_starts_its_next_attempt_with_twice_the_time(
    budgets: list[object], tmp_path: pathlib.Path
) -> None:
    """Each issue the finding names gets an hour from the delivery entry; any other keeps 30 minutes."""
    trace = _write(tmp_path, _attempt_events(4260, *_LATE, pr=False))
    found = flow_diagnosis.diagnose(read_trace(trace), since=_SINCE, until=_UNTIL).findings
    named = [issue for finding in found if finding.kind == "ran-out-of-time" for issue in finding.issues]
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    assert run.run_delivery(delivery_wiring, args, external_id="GH-77") == 0
    for issue in named:
        assert run.run_delivery(delivery_wiring, args, external_id=f"GH-{issue}") == 0
    assert budgets == [1800, *[3600] * len(named)]
    assert named == [4260]


def test_the_loop_split_step_asks_to_split_issue_4260_once_more_time_failed(tmp_path: pathlib.Path) -> None:
    """With only the first late attempt no split is asked; a second late one, with more time, asks one."""
    base = limits.parse_limits("")
    lines = _attempt_events(4260, *_LATE, pr=False)
    assert evidence_split.time_split_issues(base, ["4260"], _write(tmp_path, lines)) == ()
    lines += _attempt_events(4260, *_AGAIN, pr=False)
    assert evidence_split.time_split_issues(base, ["4260"], _write(tmp_path, lines)) == ("4260",)
