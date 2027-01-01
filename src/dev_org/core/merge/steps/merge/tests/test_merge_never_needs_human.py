"""dev-org never merges a pull request labelled needs:human (GIT-R29, issue #6084).

The label is the operator's hand: it holds a pull request back whatever its
checks and reviews say. These tests run the merge pass the loop runs, on a
fake GitHub that records every call that would merge, and keep one service
across passes so the label can come off between them. The label is written
in another case than the constant, as a person may type it on GitHub.
"""

from __future__ import annotations

from dev_org.core.merge.steps.merge import HELD_BY_HAND, MergeDecision, MergePolicy, MergeService, MergeState
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL

NUMBER = "6084"
TYPED_LABEL = "Needs:Human"


class _GitHub:
    """One open, own, green and approved pull request whose labels a test may change."""

    def __init__(self, labels: list[str]) -> None:
        self.labels = labels
        self.calls: list[tuple[str, str]] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return [
            {
                "number": NUMBER,
                "branch": f"devorg-t-GH-{NUMBER}-hold",
                "author": "dev-org-app[bot]",
                "draft": False,
                "labels": [{"name": name} for name in self.labels],
                "required_checks": True,
                "strict_up_to_date": True,
                "review_present": True,
                "approvals": 1,
                "updated_at": "2020-01-01T00:00:00Z",
            }
        ]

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

    def merging(self) -> set[str]:
        """The pull requests a pass armed or merged."""
        return {pr for kind, pr in self.calls if kind in {"arm", "merge"}}


def _held_pass() -> tuple[_GitHub, MergeService, MergeDecision]:
    """One live pass over the labelled pull request: GitHub, the service, the pass's answer."""
    github = _GitHub([TYPED_LABEL])
    service = MergeService(
        gateway=github,  # type: ignore[arg-type]  # records the calls under test
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        state=MergeState(),
    )
    return github, service, service.run_once()


def test_a_green_approved_pr_with_needs_human_stays_open() -> None:
    """Criterion 1: green checks and an approval do not get past the label."""
    github, service, decision = _held_pass()

    assert decision.action == "skip"
    assert not github.merging()
    assert NUMBER not in service.state.armed_open


def test_the_skip_reason_names_needs_human() -> None:
    """Criterion 2: the pass's answer and its record say the label holds the PR."""
    _, service, decision = _held_pass()

    assert NEEDS_HUMAN_LABEL in HELD_BY_HAND
    assert f"#{NUMBER} ({HELD_BY_HAND})" in decision.reason
    assert HELD_BY_HAND in service.state.last_action


def test_removing_the_label_lets_the_pr_merge() -> None:
    """Criterion 3: with the label off, the next pass of the same service arms the merge."""
    github, service, _ = _held_pass()
    github.labels = []

    decision = service.run_once()

    assert (decision.action, decision.pr) == ("arm", NUMBER)
    assert NUMBER in github.merging()
