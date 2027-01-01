"""Lesson issue #3842: two attempts of issue #3810 ran past their time.

Issue #3810 ran 1397 s and then 1684 s against the diagnosis's 1320 s. The
first attempt ran past its whole time, which alone earns the next attempt
twice the time; the second ran out again with that time, so the loop's split
step asks for issue #3810 to be split rather than tried a third time.
These tests replay that sequence through the delivery entry and the split step.
"""

from __future__ import annotations

import argparse
from datetime import datetime
from typing import TYPE_CHECKING

from tests.test_limits import _attempt_events
from tests.test_limits_lesson_3426 import _write, budgets

from dev_org.core.board.loop import limits
from dev_org.core.observe.flow.flow import diagnosis as flow_diagnosis
from dev_org.core.plan.groom import split_evidence
from dev_org.core.plan.slices.split.tests.test_split_evidence_steps import _Board
from dev_org.entries.commands.diagnose import read_trace
from dev_org.entries.commands.work import evidence_split
from dev_org.model.board.board import BoardIssue
from dev_org.service.delivery import delivery_wiring
from dev_org.service.delivery.attempts import run

if TYPE_CHECKING:
    import pathlib

__all__ = ["budgets"]

#: The first attempt of issue #3810: 23 minutes 17 seconds, 1397 s.
_FIRST = ("a-t-GH-3810-72e320f9dd65", "2026-12-24T16:11:51+00:00", "2026-12-24T16:35:08+00:00")
#: The second attempt of issue #3810: 28 minutes 4 seconds, 1684 s.
_SECOND = ("a-t-GH-3810-d55be7949250", "2026-12-24T16:40:00+00:00", "2026-12-24T17:08:04+00:00")


def test_the_loop_notices_issue_3810_keeps_running_to_its_time() -> None:
    """1397 s past 1320 s earns more time; 1684 s after that asks for a split."""
    default = limits.parse_limits("")
    judged = flow_diagnosis.DEFAULT_BUDGET_S
    assert limits.keeps_running_to_time([1397], judged)
    assert limits.keeps_running_to_time([1397, 1684], judged)
    assert limits.time_verdict(default, [1397], judged_s=judged) == "more"
    assert limits.time_verdict(default, [1397, 1684], judged_s=judged) == "split"


def test_the_flow_diagnosis_finds_issue_3810_ran_out_of_time_in_its_trace(tmp_path: pathlib.Path) -> None:
    """Over the lesson's window, the diagnosis reads both late attempts from the trace and names them."""
    lines = [*_attempt_events(3810, *_FIRST, pr=False), *_attempt_events(3810, *_SECOND, pr=False)]
    records = read_trace(_write(tmp_path, lines))
    since = datetime.fromisoformat("2026-12-24T16:11:51+00:00")
    until = datetime.fromisoformat("2026-12-24T17:20:35+00:00")
    found = flow_diagnosis.diagnose(records, since=since, until=until).findings
    late = [finding for finding in found if finding.kind == "ran-out-of-time"]
    assert len(late) == 1
    assert late[0].issues == (3810,)
    assert late[0].evidence == {
        "count": 2,
        "budget_s": 1320,
        "durations_s": {_FIRST[0]: 1397, _SECOND[0]: 1684},
    }


def test_the_delivery_entry_gives_issue_3810_more_time_after_its_first_run(
    budgets: list[object], tmp_path: pathlib.Path
) -> None:
    """The real delivery entry starts the second attempt of issue #3810 with an hour, not 30 minutes."""
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    _write(tmp_path, [])
    assert run.run_delivery(delivery_wiring, args, external_id="GH-3810") == 0
    _write(tmp_path, _attempt_events(3810, *_FIRST, pr=False))
    assert run.run_delivery(delivery_wiring, args, external_id="GH-3810") == 0
    assert budgets == [1800, 3600]


def test_the_loop_split_step_asks_to_split_issue_3810_after_more_time_failed(tmp_path: pathlib.Path) -> None:
    """After the first late attempt the issue gets more time; after the second it is split."""
    default = limits.parse_limits("")
    ids = ["3810", "77"]
    first = _attempt_events(3810, *_FIRST, pr=False)
    trace = _write(tmp_path, first)
    assert evidence_split.time_split_issues(default, ids, trace) == ()
    trace = _write(tmp_path, [*first, *_attempt_events(3810, *_SECOND, pr=False)])
    assert flow_diagnosis.issue_durations(read_trace(trace), 3810) == [1397, 1684]
    assert evidence_split.time_split_issues(default, ids, trace) == ("3810",)


class _LateBoard(_Board):
    """The evidence tests' board, with the field update the comment board offers."""

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.writes.append((f"update {external_id}", str(sorted(fields))))


def test_the_loop_split_step_labels_issue_3810_for_a_split_on_the_board(tmp_path: pathlib.Path) -> None:
    """The two late runs reach the board: issue #3810 gets needs:split and loses its ready label."""
    trace = _write(
        tmp_path, [*_attempt_events(3810, *_FIRST, pr=False), *_attempt_events(3810, *_SECOND, pr=False)]
    )
    issue = BoardIssue(
        external_id="3810", title="Late", labels=frozenset({"type:delivery", "ready"}), body=""
    )
    board = _LateBoard(issue)
    late = evidence_split.time_split_issues(limits.parse_limits(""), ["3810"], trace)
    endings = evidence_split.with_time_outs(evidence_split.delivery_ending_evidence(trace), late)
    flags = split_evidence.flag_split_on_evidence(board, [issue], endings=endings)
    assert [flag.external_id for flag in flags] == ["3810"]
    assert ("label 3810", "needs:split") in board.writes
    assert ("unlabel 3810", "ready") in board.writes
