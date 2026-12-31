"""A red diagnosis PR's fix issue: one priority, and filed once per red head (issue #6386).

On 31 December at 13.52 UTC the merge step filed two fix issues, #6378 and
#6379, for the same red head of PR #6364, and neither carried a priority. The
loop refuses an issue without exactly one priority, so both sat unpicked for
two hours.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.board import BoardIssue, select, slice_reasons
from dev_org.gateway.github_ci_handback import (
    DIAGNOSIS_FIX_LABELS,
    red_diagnosis_to_delivery_on,
)

if TYPE_CHECKING:
    from datetime import datetime

_BRANCH = "devorg/diagnosis-6360-red-head"
_HEAD = "6364abcdef"


@dataclass
class _Issue:
    title: str
    body: str
    labels: list[str]
    state: str = "open"


class _Board:
    """One red diagnosis PR, and a board of issues as GitHub lists them."""

    def __init__(self) -> None:
        self.pr: dict[str, object] = {"number": "6364", "branch": _BRANCH, "head_sha": _HEAD, "labels": []}
        self.issues: dict[str, _Issue] = {}

    def list_open_prs(self) -> list[dict[str, object]]:
        return [self.pr]

    def checks_in_progress(self, *, pr: str) -> bool:
        del pr
        return False

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return [{"name": "checks (3.14)", "head_sha": self.pr["head_sha"], "required": True, "log": "red"}]

    def mark_pr_draft(self, pr: str) -> None:
        raise AssertionError(pr)

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.issues[external_id].labels.append(label)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        raise AssertionError((external_id, body))

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del milestone
        number = str(6378 + len(self.issues))
        self.issues[number] = _Issue(title, body, list(labels))
        return number

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        found = [(n, i) for n, i in self.issues.items() if i.state == "open" and label in i.labels]
        return [{"number": n, "title": i.title, "labels": list(i.labels)} for n, i in found]

    def closed_issues_labelled(self, label: str, since: datetime) -> list[dict[str, object]]:
        del label, since
        return []

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        raise AssertionError((external_id, fields))


def _as_picked(issue: _Issue, number: str, labels: list[str] | None = None) -> BoardIssue:
    """The fix issue as the loop's picker reads it from the board."""
    chosen = issue.labels if labels is None else labels
    return BoardIssue(f"GH-{number}", issue.title, frozenset(chosen), body=issue.body)


def test_the_fix_issue_carries_one_priority_and_the_loop_picks_it() -> None:
    """AC1: the filed fix issue has exactly one priority, ``prio:1``, and the loop's picker chooses it."""
    board = _Board()
    assert red_diagnosis_to_delivery_on(lambda: board)() == [("6378", "6364", _HEAD)]
    issue = board.issues["6378"]
    assert [label for label in issue.labels if label.startswith("prio:")] == ["prio:1"]
    fix = _as_picked(issue, "6378")
    assert slice_reasons(fix, [fix]) == []
    assert select([fix]) is fix
    unprioritised = _as_picked(issue, "6378", [label for label in DIAGNOSIS_FIX_LABELS if label != "prio:1"])
    assert slice_reasons(unprioritised, [unprioritised]) == ["not exactly one priority (found none)"]
