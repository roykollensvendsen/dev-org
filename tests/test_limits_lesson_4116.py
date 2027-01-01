"""Lesson issue #4116: an attempt of issue #4035 ran 1437 s against 1320 s.

The engine stopped the attempt past its whole time. The loop already gives an
issue that ran past its whole time twice the time on its next attempt (issue
#1570), so this lesson needs no new rule. These tests start from this lesson's
own window and evidence: the diagnosis finds exactly that attempt, and every
issue it names starts its next attempt with twice the time, through the real
delivery entry.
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
from dev_org.service.delivery import delivery_wiring
from dev_org.service.delivery.attempts import run

if TYPE_CHECKING:
    import pathlib

__all__ = ["budgets"]

#: The late attempt of issue #4035: 23 minutes 57 seconds, 1437 s.
_LATE = ("a-t-GH-4035-3f14e264cd71", "2026-12-25T07:40:00+00:00", "2026-12-25T08:03:57+00:00")
#: The window the lesson's diagnosis measured.
_SINCE = datetime.fromisoformat("2026-12-25T07:36:50.957865+00:00")
_UNTIL = datetime.fromisoformat("2026-12-25T08:04:24.731603+00:00")


def test_the_flow_diagnosis_finds_lesson_4116s_evidence_in_its_window(tmp_path: pathlib.Path) -> None:
    """Over the lesson's window the diagnosis names issue #4035 with the lesson's exact evidence."""
    records = read_trace(_write(tmp_path, _attempt_events(4035, *_LATE, pr=False)))
    found = flow_diagnosis.diagnose(records, since=_SINCE, until=_UNTIL).findings
    late = [finding for finding in found if finding.kind == "ran-out-of-time"]
    assert len(late) == 1
    assert late[0].issues == (4035,)
    assert late[0].evidence == {"count": 1, "budget_s": 1320, "durations_s": {_LATE[0]: 1437}}


def test_the_loop_notices_issue_4035s_attempt_that_ran_to_its_time() -> None:
    """One attempt past the whole time is enough; late again with twice the time, it is a split."""
    base = limits.parse_limits('[limits]\nattempt_time = "30m"\n')
    assert limits.keeps_running_to_time([1437], 1320)
    assert limits.time_verdict(base, [1437], judged_s=1320) == "more"
    assert limits.time_verdict(base, [1437, 2700], judged_s=1320) == "split"


def test_every_issue_lesson_4116_names_starts_its_next_attempt_with_twice_the_time(
    budgets: list[object], tmp_path: pathlib.Path
) -> None:
    """Each issue the finding names gets an hour from the delivery entry; any other keeps 30 minutes."""
    trace = _write(tmp_path, _attempt_events(4035, *_LATE, pr=False))
    found = flow_diagnosis.diagnose(read_trace(trace), since=_SINCE, until=_UNTIL).findings
    named = [issue for finding in found if finding.kind == "ran-out-of-time" for issue in finding.issues]
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    assert run.run_delivery(delivery_wiring, args, external_id="GH-77") == 0
    for issue in named:
        assert run.run_delivery(delivery_wiring, args, external_id=f"GH-{issue}") == 0
    assert budgets == [1800, *[3600] * len(named)]
    assert named == [4035]
