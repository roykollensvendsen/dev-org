"""Only each reviewer's latest review counts at the merge gate (issue #1334)."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from dev_org.core.merge.steps.merge import MergePolicy, MergeService, review_summary

if TYPE_CHECKING:
    from collections.abc import Mapping

    from dev_org.core.merge.steps.merge import MergeGateway


def _review(user: str | None, state: str) -> dict[str, object]:
    return {"user": user, "state": state, "blocking": state == "CHANGES_REQUESTED"}


def test_approval_after_changes_requested_leaves_no_blocking_finding() -> None:
    reviews = [_review("supervisor", "CHANGES_REQUESTED"), _review("supervisor", "APPROVED")]
    assert review_summary(reviews) == (True, 1, 0)


def test_comment_after_changes_requested_keeps_the_request() -> None:
    reviews = [_review("supervisor", "CHANGES_REQUESTED"), _review("supervisor", "COMMENTED")]
    assert review_summary(reviews) == (True, 0, 1)


def test_dismissed_review_counts_for_nothing() -> None:
    reviews = [_review("supervisor", "CHANGES_REQUESTED"), _review("supervisor", "DISMISSED")]
    assert review_summary(reviews) == (True, 0, 0)


def test_other_reviewers_keep_their_own_latest_decision() -> None:
    reviews = [
        _review("alice", "CHANGES_REQUESTED"),
        _review("bob", "APPROVED"),
        _review("bob", "CHANGES_REQUESTED"),
        _review("alice", "APPROVED"),
    ]
    assert review_summary(reviews) == (True, 1, 1)


def test_reviews_without_an_author_each_count() -> None:
    reviews = [_review(None, "APPROVED"), _review(None, "APPROVED")]
    assert review_summary(reviews) == (True, 2, 0)


def _pr(number: str, reviews: list[dict[str, object]]) -> dict[str, object]:
    present, approvals, blocking = review_summary(reviews)
    return {
        "number": number,
        "branch": f"devorg-{number}-delivery",
        "risk": "low",
        "author": "dev-org-bot",
        "review_present": present,
        "approvals": approvals,
        "blocking_findings": blocking,
        "required_checks": True,
    }


class _Gateway:
    """A gateway that only records what was armed."""

    def __init__(self) -> None:
        self.armed: list[str] = []

    def list_open_prs(self) -> list[Mapping[str, object]]:
        return []

    def arm_auto_merge(self, *, pr: str, actor: str, context: Mapping[str, object]) -> None:
        del actor, context
        self.armed.append(pr)


def _service() -> MergeService:
    return MergeService(
        gateway=cast("MergeGateway", _Gateway()), policy=MergePolicy(merge_identity="merger"), shadow_rounds=0
    )


def test_pr_approved_after_changes_requested_is_armed() -> None:
    reviews = [_review("supervisor", "CHANGES_REQUESTED"), _review("supervisor", "APPROVED")]
    decision = _service().run_once([_pr("1245", reviews)])
    assert decision.action == "arm"
    assert decision.pr == "1245"


def test_refused_pr_is_named_with_the_gate_reason() -> None:
    blocked = [_review("supervisor", "APPROVED"), _review("supervisor", "CHANGES_REQUESTED")]
    decision = _service().run_once([_pr("1245", blocked)])
    assert decision.action == "skip"
    assert "#1245 (review has 1 blocking finding(s))" in decision.reason


def test_refused_pr_is_named_beside_the_armed_one() -> None:
    blocked = [_review("supervisor", "CHANGES_REQUESTED")]
    approved = [_review("supervisor", "APPROVED")]
    decision = _service().run_once([_pr("1245", blocked), _pr("1250", approved)])
    assert decision.action == "arm"
    assert decision.pr == "1250"
    assert "passed over #1245 (review has 1 blocking finding(s))" in decision.reason
