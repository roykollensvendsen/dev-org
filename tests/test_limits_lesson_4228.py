"""Lesson issue #4228: the attempt of issue #4200 ran close to its time.

Issue #4200 ran 1195 s against the diagnosis's 1320 s, once, and ended without
being stopped by the engine. One late attempt is chance, so its next attempt
keeps the set time; a second late attempt in a row gets twice the time, and
running out again with that time asks for a split. The loop already has these
rules (issue #1478, issue #1723), so this lesson needs no new one. These tests
start from this lesson's own window and evidence and replay the sequence
through the delivery entry and the split step.

The cause showed again on 30 December: issue #5984, issue #6045 and issue #6047
each ran past the whole time once, so each next attempt gets twice the time,
and one that runs out of that too is split.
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


#: The three attempts the cause showed again with on 30 December, past the whole time.
_PAST = {
    5984: ("a-t-GH-5984-8795f73224d4", "2026-12-30T11:40:00+00:00", "2026-12-30T13:01:17+00:00"),
    6045: ("a-t-GH-6045-17d8db7518d2", "2026-12-30T11:45:00+00:00", "2026-12-30T12:47:43+00:00"),
    6047: ("a-t-GH-6047-71211eab26aa", "2026-12-30T11:50:00+00:00", "2026-12-30T12:46:08+00:00"),
}
#: The window of the repeated finding.
_AGAIN_SINCE = datetime.fromisoformat("2026-12-30T11:35:43.181012+00:00")
_AGAIN_UNTIL = datetime.fromisoformat("2026-12-30T13:35:43.181012+00:00")


def _past_lines() -> list[str]:
    """The three late attempts of 30 December as trace lines."""
    return [line for issue, attempt in _PAST.items() for line in _attempt_events(issue, *attempt, pr=False)]


def _doubled_run(issue: int) -> list[str]:
    """A next attempt of ``issue`` that runs out of its doubled time as well."""
    attempt = (f"a-doubled-{issue}", "2026-12-30T14:00:00+00:00", "2026-12-30T15:00:00+00:00")
    return _attempt_events(issue, *attempt, pr=False)


def test_the_diagnosis_finds_the_three_late_attempts_of_30_december(tmp_path: pathlib.Path) -> None:
    """Over the repeated finding's window the diagnosis names all three issues with their durations."""
    found = flow_diagnosis.diagnose(
        read_trace(_write(tmp_path, _past_lines())), since=_AGAIN_SINCE, until=_AGAIN_UNTIL
    )
    late = [finding for finding in found.findings if finding.kind == "ran-out-of-time"]
    assert len(late) == 1
    assert sorted(late[0].issues) == sorted(_PAST)
    durations = {
        attempt[0]: seconds for attempt, seconds in zip(_PAST.values(), (4877, 3763, 3368), strict=True)
    }
    assert late[0].evidence == {"count": 3, "budget_s": 1320, "durations_s": durations}


def test_the_delivery_entry_gives_each_issue_of_30_december_twice_the_time(
    budgets: list[object], tmp_path: pathlib.Path
) -> None:
    """Each ran past its whole time once, so the real delivery entry starts its next attempt with an hour."""
    _write(tmp_path, _past_lines())
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    for issue in _PAST:
        assert run.run_delivery(delivery_wiring, args, external_id=f"GH-{issue}") == 0
    assert budgets == [3600, 3600, 3600]


def test_the_split_step_asks_to_split_the_issues_of_30_december_once_more_time_fails(
    tmp_path: pathlib.Path,
) -> None:
    """No split after one late run; each issue whose doubled attempt runs out too is split."""
    default = limits.parse_limits("")
    ids = [str(issue) for issue in _PAST]
    assert evidence_split.time_split_issues(default, ids, _write(tmp_path, _past_lines())) == ()
    again = [line for issue in _PAST for line in _doubled_run(issue)]
    trace = _write(tmp_path, [*_past_lines(), *again])
    assert evidence_split.time_split_issues(default, ids, trace) == tuple(ids)
