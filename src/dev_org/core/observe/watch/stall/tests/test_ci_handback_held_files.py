"""A red PR's hand-back is picked even when another ready PR holds its files (issue #3569).

On 23 and 24 December PR #3512 (issue #3502) failed ``checks (3.14)`` and went back to its
engine every half hour. The pick skipped the issue each time, because the ready PR #3390
(issue #3307) held a shared expected file, so ``red-ready-pr`` named PR #3512 at 01.37 UTC.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from dev_org.core.merge.ci.ci_handback import CI_EVENT, CiHandback, RedRun, review_or_ci
from dev_org.core.merge.gate.review_retry import ReviewRetry
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.model.board.board import BoardIssue, pick
from dev_org.model.names.labels import READY_LABEL

_TRACE = (
    (Path(__file__).resolve().parents[7] / "tests")
    / "fixtures"
    / "stalls"
    / "red_ready_files_held_by_ready_pr.jsonl"
)
_SHARED = (
    "## Why\n\nCommands reach machines.\n\n## Acceptance criteria\n\n- [ ] 1. One door.\n\n"
    "## Expected files\n\n- src/dev_org/commands/machines.py\n\n## Depends on\n\n- nothing\n"
)


def _trace() -> dict[str, dict[str, object]]:
    """The trace's red run, skip and stall, by event type."""
    events = map(json.loads, _TRACE.read_text(encoding="utf-8").splitlines())
    return {event["event_type"]: event for event in events}


def _issue(number: str) -> BoardIssue:
    """An issue whose ready PR is open, wanting the shared file, as the board shows it."""
    labels = frozenset({READY_LABEL, "type:delivery", "prio:2"})
    return BoardIssue(number, "", labels, has_open_pr=True, has_ready_pr=True, body=_SHARED)


def _handed_back(failed: dict[str, str]) -> list[BoardIssue]:
    """Issue #3502 as the loop sees it once its red run went back to its engine."""
    red = RedRun("3512", "checks (3.14)", failed["run_id"], failed["head_sha"], attempt=failed["attempt"])
    step = CiHandback(source=lambda _issue: red, give_up=lambda _red: None, rerun=lambda _red: None)
    retry = ReviewRetry(source=review_or_ci(lambda _issue: None, step))
    events: list[str] = []
    board = retry.reopen([_issue("3502")], started=set(), running=[], emit=lambda t, _p: events.append(t))
    assert events == [CI_EVENT]
    return board


def test_trace_3569_pr_3512s_hand_back_is_picked_past_a_ready_holder(tmp_path: Path) -> None:
    """Replay: PR #3512's hand-back is picked though PR #3390 holds its file, so no stall opens."""
    trace = _trace()
    stall = trace["flow.stalled"]["payload"]
    assert (stall["rule"], stall["subject"]) == ("red-ready-pr", "PR #3512")  # type: ignore[index]
    assert "held by #3307" in str(trace["loop.skipped"]["payload"])
    board = [*_handed_back(trace["ci.failed_again"]["payload"]), _issue("3307")]  # type: ignore[arg-type]
    skips: list[str] = []
    chosen = pick(board[:1], peers=board, on_skip=lambda _issue, reason: skips.append(reason))
    assert chosen is not None
    assert (chosen.external_id, skips) == ("3502", [])
    handed_at = datetime.fromisoformat(str(trace["ci.failed_again"]["occurred_at"]))
    red = [{"name": "checks (3.14)", "status": "COMPLETED", "conclusion": "FAILURE"}]
    snaps: list[dict[str, object]] = [{"number": 3512, "head_sha": "4bc46b7", "check_runs": red}]
    events: list[str] = []
    for minute in (0, 20, 31):  # the picked lane pushes its fix by 01.49 UTC, so nothing is red at 02.00
        broken = stall_watch.red_ready_prs(snaps)
        stall_watch.tend(
            broken,
            handed_at + timedelta(minutes=minute),
            "pass",
            lambda e, _p: events.append(e),
            tmp_path / "s",
        )
        snaps[:] = [] if minute else snaps
    assert "flow.stalled" not in events
