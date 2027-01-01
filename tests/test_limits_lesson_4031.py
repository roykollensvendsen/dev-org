"""Lesson issue #4031: the same late attempt of issue #3991, seen again.

Lesson issue #4021 covered the attempt that ran 1331 s against 1320 s and
closed a minute after this lesson's window ended, so the diagnosis named it
again. These tests start from this lesson's own window and evidence: the
diagnosis finds exactly that attempt, and every issue it names starts its next
attempt with twice the time, through the real delivery entry.
"""

from __future__ import annotations

import argparse
from datetime import datetime
from typing import TYPE_CHECKING

from tests.test_limits import _attempt_events
from tests.test_limits_lesson_3426 import _write, budgets

from dev_org.core.observe.flow.flow import diagnosis as flow_diagnosis
from dev_org.entries.commands.diagnose import read_trace
from dev_org.service.delivery import delivery_wiring
from dev_org.service.delivery.attempts import run

if TYPE_CHECKING:
    import pathlib

__all__ = ["budgets"]

#: The late attempt of issue #3991: 22 minutes 11 seconds, 1331 s.
_LATE = ("a-t-GH-3991-29c30f18fcb0", "2026-12-25T01:40:00+00:00", "2026-12-25T02:02:11+00:00")
#: The window the lesson's diagnosis measured.
_SINCE = datetime.fromisoformat("2026-12-25T01:31:08.165702+00:00")
_UNTIL = datetime.fromisoformat("2026-12-25T02:38:34.122609+00:00")


def test_the_flow_diagnosis_finds_lesson_4031s_evidence_in_its_window(tmp_path: pathlib.Path) -> None:
    """Over the lesson's window the diagnosis names issue #3991 with the lesson's exact evidence."""
    records = read_trace(_write(tmp_path, _attempt_events(3991, *_LATE, pr=False)))
    found = flow_diagnosis.diagnose(records, since=_SINCE, until=_UNTIL).findings
    late = [finding for finding in found if finding.kind == "ran-out-of-time"]
    assert len(late) == 1
    assert late[0].issues == (3991,)
    assert late[0].evidence == {"count": 1, "budget_s": 1320, "durations_s": {_LATE[0]: 1331}}


def test_every_issue_lesson_4031_names_starts_its_next_attempt_with_twice_the_time(
    budgets: list[object], tmp_path: pathlib.Path
) -> None:
    """Each issue the finding names gets an hour from the delivery entry; any other keeps 30 minutes."""
    trace = _write(tmp_path, _attempt_events(3991, *_LATE, pr=False))
    found = flow_diagnosis.diagnose(read_trace(trace), since=_SINCE, until=_UNTIL).findings
    named = [issue for finding in found if finding.kind == "ran-out-of-time" for issue in finding.issues]
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    assert run.run_delivery(delivery_wiring, args, external_id="GH-77") == 0
    for issue in named:
        assert run.run_delivery(delivery_wiring, args, external_id=f"GH-{issue}") == 0
    assert budgets == [1800, *[3600] * len(named)]
    assert named == [3991]
