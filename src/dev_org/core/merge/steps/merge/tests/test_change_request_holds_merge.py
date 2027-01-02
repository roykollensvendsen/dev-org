"""The operator's change request holds a green pull request across merge passes (GIT-R28, issue #6832).

The loop keeps one verdict memory for as long as it runs, and reuses a pull
request's last verdict while its head commit and last update stay the same
(issue #6683). These tests run several merge passes through that memory, the
way the loop does, so a hold set at one pass is neither lost at the next one
nor kept after the new attempt has pushed. Arming hands the pull request to
GitHub's auto-merge, which waits for the required checks to be green.
"""

from __future__ import annotations

from dev_org.core.merge.gate.change_request_hold import HOLD_REASON
from dev_org.core.merge.steps.merge import MergePolicy, MergeService
from dev_org.core.merge.steps.merge.verdict_memory import VerdictMemory
from dev_org.service.loop.loop_wiring.merge_pass import loop_merge_snapshots

OWNER = "acme"
REVIEWED = "6832aaaa11111111"
PUSHED = "6832bbbb22222222"


class _GitHub:
    """One own pull request with required checks on main; a test moves its head and reviews."""

    repo = f"{OWNER}/shop"

    def __init__(self) -> None:
        self.head, self.updated_at = REVIEWED, "2027-01-02T09:00:00Z"
        self.reviews: list[dict[str, object]] = []
        self.review_reads = 0

    def branch_protection(self) -> dict[str, object]:
        return {"required_checks": True}

    def list_open_prs(self) -> list[dict[str, object]]:
        pr = {"number": "6840", "branch": "devorg/6832-held", "author": "dev-org-app[bot]", "labels": []}
        return [{**pr, "head_sha": self.head, "updated_at": self.updated_at}]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        assert pr == "6840"
        self.review_reads += 1
        return self.reviews

    def pr_files(self, *, pr: str) -> list[str]:
        del pr
        return ["src/shop/totals.py"]

    def review(self, user: str, at: str) -> None:
        """A review asking for changes on the head commit; GitHub moves the update time with it."""
        self.reviews.append(
            {"state": "CHANGES_REQUESTED", "user": user, "commit_id": self.head, "submitted_at": at}
        )
        self.updated_at = at

    def push(self, at: str) -> None:
        """The new attempt pushes a new head commit."""
        self.head, self.updated_at = PUSHED, at


def _pass(github: _GitHub, memory: VerdictMemory) -> tuple[str, str]:
    """One merge pass's action and reason for the pull request, read through the loop's memory."""
    (snapshot,) = loop_merge_snapshots(github, memory)  # type: ignore[arg-type]
    service = MergeService(gateway=object(), policy=MergePolicy(), shadow_rounds=0)  # type: ignore[arg-type]
    decision = service.evaluate(snapshot)
    return decision.action, decision.reason


def test_the_operator_change_request_skips_a_green_pr_and_names_the_review() -> None:
    github, memory = _GitHub(), VerdictMemory()
    github.review(OWNER, "2027-01-02T10:00:00Z")

    first = _pass(github, memory)
    second = _pass(github, memory)  # nothing changed: the remembered verdict is reused

    assert github.review_reads == 1
    for action, reason in (first, second):
        assert action == "skip"
        assert reason.startswith(HOLD_REASON)
        assert "2027-01-02T10:00:00Z" in reason
        assert REVIEWED[:8] in reason


def test_a_push_after_the_review_lets_the_next_pass_arm_it() -> None:
    github, memory = _GitHub(), VerdictMemory()
    assert _pass(github, memory)[0] == "arm"  # green and unreviewed: armed before the review
    github.review(OWNER, "2027-01-02T10:00:00Z")
    held = _pass(github, memory)
    github.push("2027-01-02T11:00:00Z")

    action, reason = _pass(github, memory)

    assert held[0] == "skip"
    assert held[1].startswith(HOLD_REASON)
    assert action == "arm"
    assert HOLD_REASON not in reason


def test_another_login_change_request_is_no_operator_hold() -> None:
    github, memory = _GitHub(), VerdictMemory()
    github.review("passer-by", "2027-01-02T10:00:00Z")

    action, reason = _pass(github, memory)

    assert HOLD_REASON not in reason
    # The ordinary review gate still weighs it, as it weighs any reviewer's latest decision.
    assert (action, reason) == ("skip", "review has 1 blocking finding(s)")
