"""The gh case watch reads an issue's outcome and the times of its steps (issue #1348)."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING, Any

from dev_org.gateway import scenario_watch
from dev_org.gateway.scenario_watch import GhCaseWatch

if TYPE_CHECKING:
    import pytest

ISSUE = {
    "state": "CLOSED",
    "stateReason": "COMPLETED",
    "closedAt": "2026-12-17T10:05:00Z",
    "closedByPullRequestsReferences": [{"number": 9}],
}
PR = {
    "createdAt": "2026-12-17T10:01:00Z",
    "mergedAt": "2026-12-17T10:04:00Z",
    "commits": [{"authoredDate": "2026-12-17T10:00:30Z"}, {"authoredDate": "2026-12-17T10:00:00Z"}],
    "statusCheckRollup": [{"completedAt": "2026-12-17T10:02:00Z"}, {"completedAt": "2026-12-17T10:03:00Z"}],
}


def _fake(answers: dict[str, Any]) -> Any:
    def run_gh(command: list[str], **_: str) -> subprocess.CompletedProcess[str]:
        data = answers.get(command[1])
        if data is None:
            return subprocess.CompletedProcess(command, 1, "", "no")
        return subprocess.CompletedProcess(command, 0, json.dumps(data), "")

    return run_gh


def test_a_merged_issue_reports_each_step_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scenario_watch, "run_gh", _fake({"issue": ISSUE, "pr": PR}))
    seen = GhCaseWatch("me/test").observe("1")
    assert seen.outcome == "merged"
    assert seen.pr_opened is not None
    assert seen.picked is not None
    assert seen.ci_green is not None
    assert seen.merged is not None
    assert (seen.pr_opened - seen.picked, seen.ci_green - seen.pr_opened, seen.merged - seen.ci_green) == (
        60,
        120,
        60,
    )


def test_an_open_issue_is_pending(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scenario_watch, "run_gh", _fake({"issue": {"state": "OPEN"}}))
    assert GhCaseWatch("me/test").observe("1").outcome == "pending"


def test_an_issue_closed_without_a_pr_is_refused_with_only_its_close(monkeypatch: pytest.MonkeyPatch) -> None:
    closed = {"state": "CLOSED", "stateReason": "NOT_PLANNED", "closedAt": "2026-12-17T10:05:00Z"}
    monkeypatch.setattr(scenario_watch, "run_gh", _fake({"issue": closed}))
    seen = GhCaseWatch("me/test").observe("1")
    assert (seen.outcome, seen.pr_opened) == ("refused", None)
    assert seen.merged is not None
