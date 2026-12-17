"""A PR answered after review is named, and its reviewer asked again (issue #1333).

On 17 December the retry of issue #1239 answered a "changes requested" review
and CI went green on PR #1245, but the old review still blocked the merge and
the pass's message named only the PRs with a conflict or a red check. These
tests hold the fix: every open, non-draft PR the pass skips is named with its
reason, and a review an older commit answered asks its reviewer once more.
"""

from __future__ import annotations

import pytest

from dev_org.core import passed_over
from dev_org.core.merge import MergePolicy, MergeService
from dev_org.core.review_retry import stale_reviewers
from dev_org.gateway.github_review_request import GitHubReviewRequestMixin
from dev_org.gateway.service import GatewayService

OWN = "devorg/1239-answered-review"


class _Gateway:
    """A merge gateway that reports each PR's merge state and records review requests."""

    def __init__(self, states: dict[str, dict[str, object]]) -> None:
        self.states = states
        self.requested: list[tuple[str, list[str]]] = []

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        return self.states.get(pr, {"state": "clean", "failed_checks": []})

    def request_reviewers(self, *, pr: str, reviewers: list[str]) -> None:
        self.requested.append((pr, list(reviewers)))

    def main_head_sha(self) -> str:
        return "main1"


def _snapshot(number: str, **facts: object) -> dict[str, object]:
    base: dict[str, object] = {
        "number": number,
        "branch": OWN,
        "author": "dev-org-app[bot]",
        "draft": False,
        "required_checks": True,
        "review_present": True,
        "head_sha": f"head-{number}",
    }
    base.update(facts)
    return base


def _service(gateway: _Gateway) -> MergeService:
    return MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
    )


@pytest.fixture(autouse=True)
def _nobody_asked_yet(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test starts with no reviewer asked again."""
    monkeypatch.setattr(passed_over, "_ASKED", set())


def test_a_review_on_an_older_commit_is_stale() -> None:
    """The reviewer whose last deciding review asked for changes before the push still blocks."""
    reviews = [
        {"user": "roy", "state": "CHANGES_REQUESTED", "commit_id": "old"},
        {"user": "roy", "state": "COMMENTED", "commit_id": "new"},
        {"user": "ann", "state": "CHANGES_REQUESTED", "commit_id": "new"},
        {"user": "bob", "state": "CHANGES_REQUESTED", "commit_id": "old"},
        {"user": "bob", "state": "APPROVED", "commit_id": "new"},
    ]

    assert stale_reviewers(reviews, head_sha="new") == ("roy",)
    assert stale_reviewers(reviews, head_sha="") == ()


def test_a_stale_review_is_named_and_the_reviewer_asked_again_after_a_green_retry() -> None:
    """Criteria 1 and 3: the green PR waits for its reviewer, who is asked once per head."""
    gateway = _Gateway({})
    stale = _snapshot("1245", blocking_findings=1, stale_reviewers=["roy"])

    decision = _service(gateway).run_once([stale])

    assert decision.action == "skip"
    assert "#1245 (waits for the reviewer to look again; asked roy for a new review)" in decision.reason
    assert gateway.requested == [("1245", ["roy"])]

    again = _service(gateway).run_once([stale])

    assert "#1245 (waits for the reviewer to look again)" in again.reason
    assert gateway.requested == [("1245", ["roy"])]


def test_a_red_retry_is_named_but_the_reviewer_is_not_asked() -> None:
    """A retry whose CI failed is not ready to look at again."""
    gateway = _Gateway({"1245": {"state": "blocked", "failed_checks": ["tests"]}})
    stale = _snapshot("1245", blocking_findings=1, stale_reviewers=["roy"])

    decision = _service(gateway).run_once([stale])

    assert "#1245 (waits for the reviewer to look again)" in decision.reason
    assert gateway.requested == []


def test_every_open_non_draft_pr_passed_over_is_named_with_its_reason() -> None:
    """Criterion 2: a blocking review, a hold and a red check are all named; a draft is not."""
    gateway = _Gateway({"966": {"state": "dirty", "failed_checks": []}})
    prs = [
        _snapshot("1245", blocking_findings=1),
        _snapshot("1187", labels=["needs:human"]),
        _snapshot("966"),
        _snapshot("1300", draft=True),
    ]

    decision = _service(gateway).run_once(prs)

    assert "#966 (it has a rebase conflict)" in decision.reason
    assert "#1245 (review has 1 blocking finding(s))" in decision.reason
    assert "#1187 (a PR the operator holds back with needs:human is never armed)" in decision.reason
    assert "#1300" not in decision.reason


def test_the_gateway_service_and_github_pass_the_request_on() -> None:
    """The request reaches GitHub's requested-reviewers endpoint through the gateway."""
    calls: list[tuple[str, str, object]] = []

    class _Adapter(GitHubReviewRequestMixin):
        repo = "owner/repo"

        def _api(self, method: str, path: str, *, body: object = None) -> dict[str, object]:
            calls.append((method, path, body))
            return {}

    service = GatewayService(board=None, git=None, merge=_Adapter(), policy=None)  # type: ignore[arg-type]
    service.request_reviewers(pr="1245", reviewers=["roy"])

    assert calls == [("POST", "/repos/owner/repo/pulls/1245/requested_reviewers", {"reviewers": ["roy"]})]
