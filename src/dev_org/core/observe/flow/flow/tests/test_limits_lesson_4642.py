"""Lesson issue #4642: two attempts of issue #4466 were called out of time and were not.

The attempts lasted 1399 s and 1333 s against the diagnosis's 1320 s, but the
engine had worked 558 s of its 1671 s, then 490 s of its 3000 s. The rest was
dev-org's own checks and reviews. The loop doubled the time and asked for a
split, and neither could help. These tests replay the attempts from the real
trace's times, beside the same attempts with an engine that did run out.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from tests.test_limits_lesson_3426 import _write, budgets

from dev_org.core.board.loop import limits
from dev_org.core.observe.flow.flow import diagnosis as flow_diagnosis
from dev_org.core.observe.flow.flow.engine_time import finished_in_time
from dev_org.entries.commands.diagnose import read_trace
from dev_org.entries.commands.work import evidence_split
from dev_org.service.delivery import delivery_wiring
from dev_org.service.delivery.attempts import run

if TYPE_CHECKING:
    import pathlib

__all__ = ["budgets"]

FIRST, SECOND = "a-t-GH-4466-6d67f59fc270", "a-t-GH-4466-4fce712bdbf4"
#: Per attempt: its start, when the engine started, the engine's time, how long it worked, and its end.
_RUNS = {
    FIRST: ("2026-12-26T02:29:25+00:00", "2026-12-26T02:30:43+00:00", 1671, 558, "2026-12-26T02:52:44+00:00"),
    SECOND: (
        "2026-12-26T03:55:48+00:00",
        "2026-12-26T03:57:16+00:00",
        3000,
        490,
        "2026-12-26T04:18:01+00:00",
    ),
}
_SINCE = datetime.fromisoformat("2026-12-26T02:52:00+00:00")
_UNTIL = datetime.fromisoformat("2026-12-26T05:28:00+00:00")


def _attempt(attempt: str, *, ran_out: bool = False) -> list[str]:
    """One attempt of issue #4466 as trace lines; ``ran_out`` lets the engine use all its time."""
    begun, engine_start, budget, worked, ended = _RUNS[attempt]
    used = budget if ran_out else worked
    engine_end = datetime.fromisoformat(engine_start) + timedelta(seconds=used)
    over = engine_end + timedelta(seconds=60)
    end = max(datetime.fromisoformat(ended), over)
    why = "Not met: the engine's report says criterion 1 is not met."
    draft: dict[str, object] = {"external_id": "GH-4466", "pr_opened": True, "draft": True}
    draft["unchecked_criteria"] = [{"criterion": 1, "why": why}]
    events: list[tuple[str, str, dict[str, object]]] = [
        ("session.started", begun, {}),
        ("delivery.checks_time_reserved", engine_start, {"engine_budget_s": budget}),
        ("session.usage", engine_end.isoformat(), {"phase": "work"}),
        ("delivery.ended", end.isoformat(), draft),
    ]
    return [
        json.dumps({"event_type": kind, "attempt_id": attempt, "occurred_at": at, "payload": payload})
        for kind, at, payload in events
    ]


def _kinds(trace: pathlib.Path) -> dict[str, tuple[str, ...]]:
    """Each finding's kind over the lesson's window, with the attempts it names."""
    found = flow_diagnosis.diagnose(read_trace(trace), since=_SINCE, until=_UNTIL).findings
    return {finding.kind: finding.attempts for finding in found}


def test_an_issue_gets_more_time_or_a_split_only_when_its_engine_ran_out(
    budgets: list[object], tmp_path: pathlib.Path
) -> None:
    """Issue #4466 keeps its 30 minutes; an engine that ran out earns an hour, then a split."""
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    base = limits.parse_limits("")

    in_time = _write(tmp_path, [*_attempt(FIRST), *_attempt(SECOND)])
    assert run.run_delivery(delivery_wiring, args, external_id="GH-4466") == 0
    assert evidence_split.time_split_issues(base, ["4466"], in_time) == ()

    late_once = _write(tmp_path, _attempt(FIRST, ran_out=True))
    assert run.run_delivery(delivery_wiring, args, external_id="GH-4466") == 0
    assert evidence_split.time_split_issues(base, ["4466"], late_once) == ()

    late_twice = _write(tmp_path, [*_attempt(FIRST, ran_out=True), *_attempt(SECOND, ran_out=True)])
    assert evidence_split.time_split_issues(base, ["4466"], late_twice) == ("4466",)
    assert budgets == [1800, 3600]


def test_the_loop_notices_an_engine_that_keeps_running_to_its_time(tmp_path: pathlib.Path) -> None:
    """Two engines that used all their time are named out of time, and the loop's rule sees them."""
    trace = _write(tmp_path, [*_attempt(FIRST, ran_out=True), *_attempt(SECOND, ran_out=True)])
    durations = flow_diagnosis.issue_durations(read_trace(trace), 4466)
    assert limits.keeps_running_to_time(durations, flow_diagnosis.DEFAULT_BUDGET_S)
    assert _kinds(trace) == {"ran-out-of-time": (FIRST, SECOND)}


def test_a_long_attempt_whose_engine_finished_in_time_is_named_for_its_verdict(
    tmp_path: pathlib.Path,
) -> None:
    """Issue #4466's real attempts are found for their unmet criterion, not for their time."""
    trace = _write(tmp_path, [*_attempt(FIRST), *_attempt(SECOND)])
    assert _kinds(trace) == {"criteria-not-met": (FIRST, SECOND)}
    assert flow_diagnosis.issue_durations(read_trace(trace), 4466) == [0, 0]


@pytest.mark.parametrize("missing", ["delivery.checks_time_reserved", "session.usage"])
def test_an_attempt_without_the_engines_records_is_judged_by_its_whole_length(
    missing: str, tmp_path: pathlib.Path
) -> None:
    """With either record gone, nothing shows the engine ended in time, so the attempt stays late."""
    trace = _write(tmp_path, [line for line in _attempt(FIRST) if missing not in line])
    assert finished_in_time(read_trace(trace)) == frozenset()
    assert flow_diagnosis.issue_durations(read_trace(trace), 4466) == [1399]
