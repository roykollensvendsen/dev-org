"""No merge while the operator's change request is unanswered (GIT-R28, issue #6819).

A green pull request the operator has just sent back with "changes requested"
must not be armed before the new attempt has pushed. These tests read the
pull request the way the loop's merge pass does, from a fake GitHub, and hand
the snapshot to the merge gates.
"""

from __future__ import annotations

from dev_org.core.merge.gate.change_request_hold import HOLD_REASON
from dev_org.core.merge.steps.merge import MergePolicy, MergeService
from dev_org.service.loop.loop_wiring.merge_pass import loop_merge_snapshots

OWNER = "acme"
REVIEWED = "6819aaaa11111111"
PUSHED = "6819bbbb22222222"


class _GitHub:
    """One green own pull request with the reviews given."""

    repo = f"{OWNER}/shop"

    def __init__(self, reviews: list[dict[str, object]], head: str = REVIEWED) -> None:
        self.reviews, self.head = reviews, head

    def branch_protection(self) -> dict[str, object]:
        return {"required_checks": True}

    def list_open_prs(self) -> list[dict[str, object]]:
        pr = {"number": "6830", "branch": "devorg/6819-held", "author": "dev-org-app[bot]"}
        return [{**pr, "labels": [], "head_sha": self.head, "updated_at": "2027-01-02T10:00:00Z"}]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        assert pr == "6830"
        return self.reviews

    def pr_files(self, *, pr: str) -> list[str]:
        del pr
        return ["src/shop/totals.py"]


def _review(state: str, user: str = OWNER, commit: str = REVIEWED) -> dict[str, object]:
    return {"state": state, "user": user, "commit_id": commit, "submitted_at": "2027-01-02T09:00:00Z"}


def _decide(github: _GitHub) -> tuple[str, str]:
    """The merge gates' action and reason for the one pull request, as the merge pass reads it."""
    (snapshot,) = loop_merge_snapshots(github)  # type: ignore[arg-type]
    service = MergeService(gateway=object(), policy=MergePolicy(), shadow_rounds=0)  # type: ignore[arg-type]
    decision = service.evaluate(snapshot)
    return decision.action, decision.reason


def test_a_change_request_holds_a_green_pr() -> None:
    action, reason = _decide(_GitHub([_review("CHANGES_REQUESTED")]))

    assert action == "skip"
    assert reason.startswith(HOLD_REASON)
    assert "2027-01-02T09:00:00Z" in reason  # the reason names the review
    assert REVIEWED[:8] in reason


def test_a_push_after_the_review_lifts_the_hold() -> None:
    action, reason = _decide(_GitHub([_review("CHANGES_REQUESTED")], head=PUSHED))

    assert (action, HOLD_REASON in reason) == ("arm", False)


def test_other_reviews_hold_nothing() -> None:
    others = [
        [_review("APPROVED")],
        [_review("COMMENTED")],
        [_review("CHANGES_REQUESTED", user="passer-by"), _review("APPROVED", user="passer-by")],
        [_review("CHANGES_REQUESTED"), _review("APPROVED")],
    ]
    decisions = [_decide(_GitHub(reviews)) for reviews in others]

    assert [action for action, _ in decisions] == ["arm"] * len(others)
    # Another login's open change request is no operator's hold, though it still blocks.
    assert _decide(_GitHub([_review("CHANGES_REQUESTED", user="passer-by")]))[1].count(HOLD_REASON) == 0
