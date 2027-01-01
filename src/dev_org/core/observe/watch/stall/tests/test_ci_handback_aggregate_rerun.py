"""A red run whose rerun moves no run or attempt is handed back on the next look (issue #4529).

On 25 December PR #4365 (issue #4329) failed the aggregate gate
`checks (3.14)`, whose log names no test, and sat ready and red for 38
minutes. The head's first rerun was asked, but the run was then marked
handled, so the next look with the same run handed nothing back and the
stall rule red-ready-pr stayed broken.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.merge.ci import red_pr_sweep
from dev_org.core.merge.ci.ci_handback import CI_EVENT, CiHandback, RedRun
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from pathlib import Path

CHECK = "checks (3.14)"
LOG = (
    "the sorting of the changed files, a test group, the group planner, a module's "
    "tests or a contract test failed or was cancelled; this aggregate gate is red so "
    "the change cannot merge\nProcess completed with exit code 1.\n"
)
HEAD = "112e75254310613828428a30b5c061354d589721"
RED_SINCE = datetime(2026, 12, 25, 23, 0, tzinfo=UTC)


def _same_run(_issue: BoardIssue) -> RedRun:
    """Every look meets the same aggregate-gate run: rerunning it changes no run or attempt."""
    return RedRun(pr="4365", check=CHECK, run_id="r1", head_sha=HEAD, log=LOG)


def _snapshots() -> list[dict[str, object]]:
    """PR #4365 as the merge pass saw it: ready, with its required check failed."""
    runs = [{"name": CHECK, "status": "COMPLETED", "conclusion": "FAILURE"}]
    return [{"number": 4365, "head_sha": HEAD, "draft": False, "check_runs": runs}]


def _stalls(events: list[tuple[str, dict[str, object]]]) -> list[object]:
    """The subjects the stall watch named as stalled."""
    return [payload["subject"] for event, payload in events if event == "flow.stalled"]


def test_trace_4529_the_look_after_a_rerun_hands_pr_4365_back_and_relieves_the_stall(
    tmp_path: Path,
) -> None:
    """Replay: the next look with the same red run hands PR #4365 back, so red-ready-pr is relieved."""
    events: list[tuple[str, dict[str, object]]] = []
    step = CiHandback(
        source=_same_run,
        give_up=lambda _red: None,
        rerun=lambda _red: None,
        emit=red_pr_sweep.noting(lambda _event, _payload: None),
    )
    issue = BoardIssue(external_id="GH-4329", title="", has_open_pr=True)

    def look(now: datetime) -> None:
        stalled = stall_watch.red_ready_prs(_snapshots())
        stall_watch.tend(stalled, now, "pass", lambda e, p: events.append((e, p)), tmp_path / "s")

    look(RED_SINCE)
    assert step(issue) is None  # the first look asks the head's one rerun
    sent = step(issue)  # the next look meets the same run and hands it back
    assert sent is not None
    assert (sent.pr, sent.event) == ("4365", CI_EVENT)
    assert red_pr_sweep.handed_back("4365", HEAD)
    look(RED_SINCE + timedelta(minutes=38))  # the 38 minutes of the trace are no stall now
    assert _stalls(events) == []
    look(RED_SINCE + timedelta(minutes=68))  # no lane took it for 30 minutes after the hand-back
    assert _stalls(events) == ["PR #4365"]
