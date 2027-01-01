"""The review-ask step lifts a hold after a restart, and asks again after a fix.

A review already given lifts the hold, even after a restart (issue #4841).
PR #4760 got its approving review, yet stayed held: the merge state that
remembered this step put ``needs:human`` on was empty after a loop restart.
The step's own review comment on the pull request now stands in for it.

A PR fixed after a change request asks its reviewer again, once (issue #4965).
"""

from __future__ import annotations

from datetime import UTC, datetime

from dev_org.core.merge.steps.merge import PullRequest
from dev_org.core.merge.steps.merge.review_ask import (
    REREVIEW_DUE,
    ask_after_fix,
    lift_if_reviewed,
    review_comment,
)
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL


class _Gateway:
    """GitHub with the comments a pull request carries."""

    def __init__(self, comments: list[str]) -> None:
        self.comments = comments
        self.removed: list[str] = []

    def issue_comments(self, external_id: str) -> list[str]:
        del external_id
        return self.comments

    def remove_issue_label(self, number: str, label: str) -> None:
        del number
        self.removed.append(label)


def _held() -> PullRequest:
    return PullRequest(
        number="4760", head_sha="head", labels=frozenset({NEEDS_HUMAN_LABEL}), needs_human=True
    )


def _lift(gateway: _Gateway) -> PullRequest:
    return lift_if_reviewed({}, gateway, _held(), lambda _pr: True, lambda *_args: None)


def test_an_approved_pr_is_let_go_after_a_restart_with_an_empty_merge_state() -> None:
    gateway = _Gateway([review_comment(_held(), "risk class high needs one review")])
    lifted = _lift(gateway)
    assert not lifted.is_held
    assert gateway.removed == [NEEDS_HUMAN_LABEL]


def test_a_label_the_owner_put_on_without_the_comment_stays() -> None:
    gateway = _Gateway(["I hold this one myself."])
    assert _lift(gateway).is_held
    assert gateway.removed == []


NOW = datetime(2026, 12, 27, 2, 51, tzinfo=UTC)
REVIEW = {
    "state": "CHANGES_REQUESTED",
    "user": "supervisor",
    "commit_id": "old",
    "submitted_at": "2026-12-26T09:37:00Z",
}


class _ReviewGateway:
    """A GitHub stand-in that answers one review list and remembers each ask."""

    def __init__(self, reviews: list[dict[str, object]]) -> None:
        self.reviews = reviews
        self.asks: list[tuple[str, list[str]]] = []

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        assert pr
        return self.reviews

    def request_reviewers(self, *, pr: str, reviewers: list[str]) -> None:
        self.asks.append((pr, reviewers))


def _ignore(_name: str, _payload: dict[str, object]) -> None:
    """A journal that keeps nothing."""


def _snapshot(head: str) -> dict[str, object]:
    return {"number": "4679", "head_sha": head, "checks": "SUCCESS"}


def test_a_fix_after_a_change_request_asks_again_once() -> None:
    gateway, asked, events = _ReviewGateway([REVIEW]), set(), []

    def record(name: str, payload: dict[str, object]) -> None:
        events.append((name, payload))

    for _ in range(2):
        out = ask_after_fix([_snapshot("new")], gateway, asked, record, NOW)
    assert gateway.asks == [("4679", ["supervisor"])]
    assert [name for name, _ in events] == ["merge.rereview_due"]
    assert events[0][1]["reviewer"] == "supervisor"
    assert events[0][1]["hours"] == 17.2
    assert out[0][REREVIEW_DUE] == {"reviewer": "supervisor", "hours": 17.2}


def test_no_new_commit_since_the_request_is_left_alone() -> None:
    gateway, events = _ReviewGateway([REVIEW]), []
    out = ask_after_fix([_snapshot("old")], gateway, set(), lambda *a: events.append(a), NOW)
    assert gateway.asks == []
    assert events == []
    assert REREVIEW_DUE not in out[0]


def test_a_red_fix_waits_for_green_before_asking() -> None:
    gateway = _ReviewGateway([REVIEW])
    snap = {**_snapshot("new"), "checks": "FAILURE"}
    ask_after_fix([snap], gateway, set(), _ignore, NOW)
    assert gateway.asks == []


def test_an_approval_after_the_request_asks_nobody() -> None:
    approval = {"state": "APPROVED", "user": "supervisor", "commit_id": "new"}
    gateway = _ReviewGateway([REVIEW, approval])
    ask_after_fix([_snapshot("new")], gateway, set(), _ignore, NOW)
    assert gateway.asks == []
