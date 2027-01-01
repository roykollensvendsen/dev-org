"""The merge pass holds a needs:human pull request, says why, and frees it without the label (issue #6038).

GIT-R29: dev-org never merges a pull request labelled ``needs:human``,
whatever its checks and reviews say. dev-org merges only by arming GitHub's
auto-merge, so a held pull request must get no arm call and no merge call.
One service keeps its state across the passes, as the loop's service does.
"""

from __future__ import annotations

from dev_org.core.merge.steps.merge import MergeDecision, MergePolicy, MergeService, MergeState
from dev_org.core.merge.steps.merge.model import HELD_BY_HAND

NUMBER = "6038"


def _github_pr(labels: list[str]) -> dict[str, object]:
    """One open pull request as GitHub's reader gives it: own, non-draft, green and approved."""
    return {
        "number": NUMBER,
        "branch": f"devorg-t-GH-{NUMBER}-fix",
        "author": "dev-org-app[bot]",
        "draft": False,
        "labels": [{"name": name} for name in labels],
        "required_checks": True,
        "strict_up_to_date": True,
        "review_present": True,
        "approvals": 1,
        "updated_at": "2020-01-01T00:00:00Z",
    }


class _FakeGitHub:
    """A GitHub with one open pull request whose labels a test can change between passes."""

    def __init__(self, labels: list[str]) -> None:
        self.labels = labels
        self.calls: list[tuple[str, str]] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return [_github_pr(self.labels)]

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "clean", "failed_checks": []}

    def arm_auto_merge(self, *, pr: str, actor: str, context: object) -> None:
        del actor, context
        self.calls.append(("arm", pr))

    def merge_pr(self, *, pr: str, **_: object) -> bool:
        self.calls.append(("merge", pr))
        return True

    def disarm_auto_merge(self, *, pr: str) -> None:
        self.calls.append(("disarm", pr))

    def rebase_pr(self, *, pr: str) -> bool:
        self.calls.append(("rebase", pr))
        return True

    def pr_merged(self, *, pr: str) -> bool:
        del pr
        return False

    def main_head_sha(self) -> str:
        return "main"

    def merged_or_armed(self) -> set[str]:
        """The pull requests the pass armed or merged."""
        return {pr for kind, pr in self.calls if kind in {"arm", "merge"}}


def _service(github: _FakeGitHub) -> MergeService:
    """A live merge service, past its shadow rounds, that keeps its state between passes."""
    return MergeService(
        gateway=github,  # type: ignore[arg-type]  # records the calls under test
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        state=MergeState(),
    )


def _held_pass() -> tuple[_FakeGitHub, MergeService, MergeDecision]:
    """One pass over the labelled pull request: GitHub, the service and what the pass returned."""
    github = _FakeGitHub(["needs:human"])
    service = _service(github)
    return github, service, service.run_once()


def test_a_green_approved_own_pr_with_needs_human_is_neither_merged_nor_armed() -> None:
    """Criterion 1: the label holds the pull request, whatever the checks and reviews say."""
    github, service, _ = _held_pass()

    assert NUMBER not in github.merged_or_armed()
    assert NUMBER not in service.state.armed_open
    assert service.state.armed_pr != NUMBER


def test_the_pass_record_names_needs_human_as_the_reason_it_waited() -> None:
    """Criterion 2: the pass's answer and its last action both name the label."""
    _, service, decision = _held_pass()

    held = f"#{NUMBER} ({HELD_BY_HAND})"
    assert decision.action == "skip"
    assert held in decision.reason
    assert "needs:human" in HELD_BY_HAND
    assert held in service.state.last_action


def test_the_same_pr_is_merged_on_the_next_pass_once_the_label_is_off() -> None:
    """Criterion 3: taking the label off is all it takes; the next pass arms the merge."""
    github, service, _ = _held_pass()
    github.labels = []

    decision = service.run_once()

    assert decision.action == "arm"
    assert decision.pr == NUMBER
    assert NUMBER in github.merged_or_armed()
