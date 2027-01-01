"""A ready pull request that fails CI goes back to its engine at once (issue #3579).

PR #3563 (issue #3547) was opened ready at 02.15 UTC on 24 December, and its delivery kept
the claim on the issue. CI failed, and the loop picked the issue at 02.36 to fix it, but the
claim refused that start. The loop then waited for a push nobody was making, and the rule
``red-ready-pr`` stalled at 03.03.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tests.test_delivery_entry import _run_with_result

from dev_org.adapters.gateway.service import OperationJournal
from dev_org.core.merge.ci.ci_handback import CI_EVENT, CiHandback, RedRun, review_or_ci
from dev_org.core.merge.gate.review_retry import ReviewRetry
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    import pytest

_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_ready_claim_kept.jsonl"
_HEAD = "bf0664e392df866f37dd6d6840bfc54cd4428ee2"
_CHECK = "checks (3.14)"


def _of(kind: str) -> list[dict[str, Any]]:
    """The trace's events of one kind, oldest first."""
    events = map(json.loads, _TRACE.read_text(encoding="utf-8").splitlines())
    return [event for event in events if event["event_type"] == kind]


def _at(event: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(event["occurred_at"])


def _snapshot(*, pushed: bool) -> dict[str, object]:
    """PR #3563 as the merge pass sees it: red, or its new head's checks running after a push."""
    run = {"name": _CHECK, "status": "IN_PROGRESS" if pushed else "COMPLETED", "conclusion": "FAILURE"}
    return {"number": 3563, "head_sha": "pushed" if pushed else _HEAD, "check_runs": [run]}


def _handed_back() -> list[str]:
    """The events of the loop's look at issue #3547, whose PR is red again after its rerun."""
    red = RedRun(pr="3563", check=_CHECK, run_id="51488323245", head_sha=_HEAD, log="", attempt="2")
    step = CiHandback(source=lambda _issue: red, give_up=lambda _red: None, rerun=lambda _red: None)
    retry = ReviewRetry(source=review_or_ci(lambda _issue: None, step))
    issue = BoardIssue(external_id="3547", title="", has_open_pr=True, has_ready_pr=True)
    events: list[str] = []
    retry.reopen([issue], started={"3547"}, running=[], emit=lambda kind, _payload: events.append(kind))
    return events


def test_trace_3579_pr_3563s_fix_turn_starts_so_red_ready_pr_never_stalls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replay: the delivery that opened PR #3563 gives its claim back, so the fix turn starts and pushes."""
    (stall,) = _of("flow.stalled")
    assert (stall["payload"]["rule"], stall["payload"]["subject"]) == ("red-ready-pr", "PR #3563")
    opened, refused = _of("delivery.ended")
    assert opened["payload"]["draft"] is False
    assert "already started by another worker" in refused["payload"]["reason"]

    journal = OperationJournal()  # one journal for both runs, as the loop's deliveries share
    assert _run_with_result(tmp_path, monkeypatch, journal, draft=False) == 0
    assert _handed_back() == [CI_EVENT]
    pushed = _run_with_result(tmp_path, monkeypatch, journal, draft=False) == 0

    events: list[tuple[str, dict[str, object]]] = []

    def look(now: datetime, *, pushed_fix: bool) -> None:
        broken = stall_watch.red_ready_prs([_snapshot(pushed=pushed_fix)])
        stall_watch.tend(broken, now, "pass", lambda e, p: events.append((e, p)), tmp_path / "s")

    look(_at(stall) - timedelta(seconds=stall["payload"]["age_seconds"]), pushed_fix=False)
    look(_at(_of("loop.picked")[0]), pushed_fix=False)
    for skipped in _of("loop.skipped"):  # the looks that waited for a push
        look(_at(skipped), pushed_fix=pushed)
    look(_at(stall), pushed_fix=pushed)
    assert [p["subject"] for e, p in events if e == "flow.stalled"] == []
