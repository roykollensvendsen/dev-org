"""A green pull request last checked before the layer-folder move is checked again first (issue #6686).

PR #6665 was green on a main from before the move and would have brought a
removed folder back. These tests run the whole merge pass through the loop's
gateway and GitHub's comparison answers, with one pull request cut before the
move and one cut after it.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from dev_org.adapters.gateway.github.plan_change import GitHubPlanChangeMixin
from dev_org.core.merge.steps.merge import (
    MergePolicy,
    MergeService,
    MergeState,
    PullRequest,
    make_merge_policy,
)
from dev_org.core.merge.steps.merge.move_recheck import BEFORE_MOVE, MOVE_COMMIT, UNREADABLE, move_hold
from dev_org.service.loop.loop_wiring.timed_gateway import TimedGateway

OLD, NEW = "6665", "6690"


def _pr(number: str) -> PullRequest:
    """One green, own, unprotected PR the merge gates pass."""
    return PullRequest(
        number=number,
        branch=f"devorg-t-GH-{number}-fix",
        author="dev-org-app[bot]",
        required_checks=True,
        review_present=True,
        approvals=1,
    )


class FakeGitHub(GitHubPlanChangeMixin):
    """Two green PRs; ``behind`` says how many of the move's commits each head lacks."""

    repo = "owner/repo"

    def __init__(self) -> None:
        self.prs = {number: _pr(number) for number in (OLD, NEW)}
        self.behind = {OLD: 5, NEW: 0}
        self.calls: list[str] = []
        self.updates = True
        self.compare_error = ""

    def _api(self, method: str, path: str, *, body: Any = None) -> Any:
        del method, body
        kind, _, rest = path.removeprefix("/repos/owner/repo/").partition("/")
        if kind == "pulls":
            return {"head": {"sha": f"head-{rest}"}, "base": {"ref": "main"}}
        if self.compare_error:
            raise RuntimeError(self.compare_error)
        base, _, head = rest.partition("...")
        assert (kind, base) == ("compare", MOVE_COMMIT)
        return {"behind_by": self.behind[head.removeprefix("head-")]}

    def list_open_prs(self) -> list[dict[str, object]]:
        return [dataclasses.asdict(pr) for pr in self.prs.values()]

    def pr_files(self, *, pr: str) -> list[str]:
        del pr
        return []

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return []

    def branch_protection(self) -> dict[str, object]:
        return {"required_checks": True, "strict": False}

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "clean", "failed_checks": []}

    def arm_auto_merge(self, *, pr: str, actor: str, context: object) -> None:
        del actor, context
        self.calls.append(f"arm {pr}")
        self.prs[pr] = dataclasses.replace(self.prs[pr], auto_merge_armed=True)

    def disarm_auto_merge(self, *, pr: str) -> None:
        self.calls.append(f"disarm {pr}")

    def rebase_pr(self, *, pr: str) -> bool:
        self.calls.append(f"update {pr}")
        if self.updates:
            self.behind[pr] = 0
        return self.updates

    def pr_merged(self, *, pr: str) -> bool:
        del pr
        return False

    def merged_pull_request(self, *, pr: str) -> dict[str, object] | None:
        del pr
        return None

    def main_head_sha(self) -> str:
        return "main"


def _service(github: FakeGitHub) -> MergeService:
    """The merge service over the gateway the loop's merge pass uses."""
    host: Any = github
    return MergeService(
        gateway=TimedGateway(board=host, git=host, merge=host, policy=make_merge_policy()),
        policy=MergePolicy(require_branch_protection=False),
        state=MergeState(shadow_rounds=0),
    )


def test_a_pr_checked_before_the_move_is_checked_again_before_it_is_armed() -> None:
    github = FakeGitHub()
    service = _service(github)

    first = service.run_once()

    assert github.calls == [f"update {OLD}", f"arm {NEW}"]
    assert f"#{OLD} ({BEFORE_MOVE})" in first.reason

    service.run_once()

    assert github.calls == [f"update {OLD}", f"arm {NEW}", f"arm {OLD}"]


def test_a_pr_that_cannot_be_updated_past_the_move_is_handed_on_unarmed() -> None:
    github = FakeGitHub()
    github.updates = False

    decision = _service(github).run_once()

    assert f"arm {OLD}" not in github.calls
    assert decision.refused_prs == (OLD,)


@pytest.mark.parametrize(
    ("error", "hold"),
    [
        ("github api GET /compare -> 404: Not Found", ""),  # another repository has no such commit
        ("github api GET /compare -> 502: Bad Gateway", UNREADABLE),
    ],
)
def test_an_unread_comparison_holds_only_where_the_move_exists(error: str, hold: str) -> None:
    github = FakeGitHub()
    github.compare_error = error
    assert move_hold(github, OLD) == hold


def test_a_gateway_that_cannot_compare_keeps_the_old_behaviour() -> None:
    assert move_hold(object(), OLD) == ""
