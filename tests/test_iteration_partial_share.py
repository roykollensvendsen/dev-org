"""The iteration report's partial share per criteria count (BOARD-R26, issue #5700).

The milestone read hands over each issue's criteria count, on GitHub and on
a local board alike; the core folds the log's delivery endings into one
outcome per attempt; and the report gives a share for two and for three
criteria, reading ``no deliveries`` for a count nothing was delivered for.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.adapters.gateway.github.milestone import GitHubMilestoneMixin
from dev_org.adapters.gateway.local import LocalBoard, LocalBoardAdapter
from dev_org.core.generation.build.iteration_report import build_iteration_report, delivery_outcomes
from dev_org.core.observe.log.log import LogRecord

if TYPE_CHECKING:
    from pathlib import Path

_TWO = "## Acceptance criteria\n\n- [ ] 1. One.\n- [ ] 2. Two.\n"
_THREE = _TWO + "- [x] 3. Three.\n"


class _FakeGitHub(GitHubMilestoneMixin):
    """The milestone mixin over a canned API: one milestone, three items."""

    repo = "owner/project"

    def _api_list(
        self, method: str, path: str, *, body: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        del method, body  # the canned API answers by path alone
        if "/milestones" in path:
            return [{"number": 5, "title": "Iteration 4"}]
        return [
            {"number": 11, "state": "closed", "state_reason": "completed", "body": _TWO},
            {"number": 12, "state": "open", "body": _THREE},
            {"number": 13, "state": "open", "pull_request": {}, "body": _TWO},
        ]


def test_the_github_milestone_read_gives_each_issues_criteria_count() -> None:
    assert _FakeGitHub().milestone_issues("Iteration 4") == [
        {"number": 11, "state": "closed", "state_reason": "completed", "criteria_count": 2},
        {"number": 12, "state": "open", "state_reason": "", "criteria_count": 3},
    ]


def test_the_local_milestone_read_gives_each_issues_criteria_count(tmp_path: Path) -> None:
    board = LocalBoard(tmp_path)
    board.save_issue("11", {"external_id": "11", "state": "Done", "milestone": "Iteration 4", "body": _TWO})
    board.save_issue(
        "12", {"external_id": "12", "state": "Ready", "milestone": "Iteration 4", "body": _THREE}
    )
    assert LocalBoardAdapter(board=board).milestone_issues("Iteration 4") == [
        {"number": "11", "state": "closed", "state_reason": "", "criteria_count": 2},
        {"number": "12", "state": "open", "state_reason": "", "criteria_count": 3},
    ]


def _record(event_type: str, issue: int, attempt: int, **payload: object) -> LogRecord:
    return LogRecord.from_dict(
        {
            "event_type": event_type,
            "issue": issue,
            "attempt": attempt,
            "occurred_at": "2026-12-02T08:00:00Z",
            "payload": payload,
        }
    )


def test_each_ended_attempt_is_one_delivery_and_a_partial_end_marks_it() -> None:
    issues = [{"number": 11, "criteria_count": 2}, {"number": 12, "criteria_count": 3}, {"number": 14}]
    records = [
        _record("delivery.started", 11, 1),
        _record("delivery.finished", 11, 1, outcome="partial"),
        _record("pr.merged", 11, 2, pr=21),
        _record("pr.merged", 12, 1, pr=22),
        _record("pr.merged", 14, 1, pr=24),
        _record("pr.merged", 99, 1, pr=99),
    ]
    report = build_iteration_report(delivery_outcomes(issues, records, "Iteration 4"), "Iteration 4")
    assert (report.share_for(2).deliveries, report.share_for(2).partial) == (2, 1)
    assert (report.share_for(3).deliveries, report.share_for(3).partial) == (1, 0)


def test_a_criteria_count_with_no_deliveries_reads_no_deliveries_never_zero_percent() -> None:
    issues = [{"number": 11, "criteria_count": 2}, {"number": 12, "criteria_count": 3}]
    records = [_record("delivery.finished", 11, 1, outcome="partial")]
    text = build_iteration_report(delivery_outcomes(issues, records, "Iteration 4"), "Iteration 4").render()
    assert "2 criteria: 1 of 1 delivery ended partial (100%)." in text
    assert "3 criteria: no deliveries." in text
    assert "(0%)" not in text
