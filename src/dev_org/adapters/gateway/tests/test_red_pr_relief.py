"""A red pull request handed back with no new commit for 2 hours is closed (issue #3625).

PR #3390 (issue #3307) went back to its engine at 17.40 UTC on 23 December
and no rework came. The merge pass passed it over as red, and the pick pass
skipped issue #3307 because it already had an open PR, for 13 hours.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github_ci_handback import relieved_on
from dev_org.core.merge.ci import red_pr_sweep
from dev_org.core.merge.ci.red_pr_sweep import HANDED_BACK, RELIEVED_EVENT, RedPrSweep
from dev_org.core.merge.drafts.ready_on_ci_round import WaitingDrafts
from dev_org.model.board import board
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from pathlib import Path

_HANDED_BACK_AT = datetime.fromisoformat("2026-12-23T17:40:00+00:00")
_HEAD = "3390abc0ffee1234"
_Events = list[tuple[str, dict[str, object]]]
_LOG = "FAILED tests/test_rows.py::test_every_row_sits_where_its_rule_puts_it - AssertionError: row 4"


@dataclass
class _GitHub:
    """PR #3390 red on its head, as the gateway reads it, and what was written."""

    head: str = _HEAD
    open: bool = True
    comments: list[tuple[str, str]] = field(default_factory=list)
    closed: list[str] = field(default_factory=list)

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": "3390", "head_sha": self.head, "branch": "devorg/3307-rows"}] if self.open else []

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return [{"name": "checks (3.14)", "run_id": "9", "head_sha": self.head, "log": _LOG}]

    def checks_in_progress(self, *, pr: str) -> bool:
        del pr
        return False

    def mark_pr_draft(self, pr: str) -> None:
        raise AssertionError(pr)

    def add_issue_label(self, external_id: str, label: str) -> None:
        raise AssertionError(external_id, label)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.closed.append(external_id)
        self.open = fields.get("state") != "closed"


def _append(events: _Events, kind: str, payload: dict[str, object]) -> None:
    events.append((kind, payload))


def _at(now: list[datetime]) -> float:
    return now[0].timestamp()


def _handed_back(tmp_path: Path) -> WaitingDrafts:
    register = WaitingDrafts(tmp_path / "w.json")
    register.hold_for_handback("3307", "3390")
    register.note_red("3390", HANDED_BACK)
    register.note_red("3390@head", _HEAD)
    return register


def _sweep(github: _GitHub, register: WaitingDrafts, now: list[datetime], events: _Events) -> RedPrSweep:
    return RedPrSweep(
        lambda: [("3307", "3390")] if github.open else [],
        lambda kind, payload: _append(events, kind, payload),
        register=register,
        clock=lambda: _at(now),
        relieve=relieved_on(lambda: github),
    )


def test_pr_3390_is_closed_after_2_hours_and_3307_is_picked_again(tmp_path: Path) -> None:
    github, register = _GitHub(), _handed_back(tmp_path)
    events: _Events = []
    now = [_HANDED_BACK_AT]
    sweep = _sweep(github, register, now, events)
    while now[0] < _HANDED_BACK_AT + timedelta(minutes=118):
        sweep()
        now[0] += timedelta(minutes=2)
    assert github.open
    now[0] = _HANDED_BACK_AT + timedelta(hours=2)
    sweep()
    assert github.closed == ["3390"]
    issue = BoardIssue(external_id="GH-3307", title="rows", has_open_pr=bool(github.list_open_prs()))
    assert "it already has an open PR" not in board.wait_reasons(issue)
    assert register.handback_issues() == frozenset()


def test_the_close_is_recorded_as_relieved_with_the_wait(tmp_path: Path) -> None:
    github = _GitHub()
    events: _Events = []
    now = [_HANDED_BACK_AT]
    sweep = _sweep(github, _handed_back(tmp_path), now, events)
    sweep()
    now[0] += timedelta(hours=2, minutes=1)
    sweep()
    relieved = [payload for kind, payload in events if kind == RELIEVED_EVENT]
    assert relieved == [{"rule": red_pr_sweep.RELIEF_RULE, "pr": "3390", "issue": "3307", "waited_s": 7260}]


def test_the_issue_gets_the_failing_test_and_its_message_and_the_branch_is_kept() -> None:
    github = _GitHub()
    assert relieved_on(lambda: github)("3307", "3390", _HEAD, 7200.0)
    written = dict(github.comments)
    assert "test_every_row_sits_where_its_rule_puts_it - AssertionError: row 4" in written["3307"]
    assert "branch is kept" in written["3307"]
    assert github.closed == ["3390"]  # closed by its state alone: no branch is deleted


def test_a_new_commit_since_the_hand_back_keeps_the_pr_open() -> None:
    github = _GitHub(head="newhead")
    assert not relieved_on(lambda: github)("3307", "3390", _HEAD, 7200.0)
    assert github.open


def test_a_new_hand_back_on_a_new_head_starts_its_own_two_hours(tmp_path: Path) -> None:
    github, register = _GitHub(), _handed_back(tmp_path)
    events: _Events = []
    now = [_HANDED_BACK_AT]
    sweep = _sweep(github, register, now, events)
    sweep()
    now[0] += timedelta(hours=1)
    github.head = "secondhead"
    register.note_red("3390@head", "secondhead")
    sweep()
    now[0] += timedelta(hours=1, minutes=30)
    sweep()
    assert github.open
