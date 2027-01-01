"""A green, approved pull request labelled needs:human is never merged (GIT-R29, issue #5994).

The merge pass reads the open pull requests from GitHub itself, as the loop
does, and dev-org merges a pull request only by arming GitHub's auto-merge.
So the proof is that no arm call reaches the fake GitHub for the held pull
request, while the same pull request without the label is armed.
"""

from __future__ import annotations

from dev_org.core.merge.steps.merge import MergePolicy, MergeService, MergeState


def _github_pr(labels: list[str]) -> dict[str, object]:
    """One open pull request as GitHub's reader gives it: own, green and approved."""
    return {
        "number": "5994",
        "branch": "devorg-t-GH-5994-fix",
        "author": "dev-org-app[bot]",
        "labels": [{"name": name} for name in labels],
        "required_checks": True,
        "strict_up_to_date": True,
        "review_present": True,
        "approvals": 1,
        "updated_at": "2020-01-01T00:00:00Z",
    }


class _FakeGitHub:
    """A GitHub that lists one pull request and records every call that merges or moves it."""

    def __init__(self, pr: dict[str, object]) -> None:
        self.pr = pr
        self.calls: list[tuple[str, str]] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return [self.pr]

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "clean", "failed_checks": []}

    def arm_auto_merge(self, *, pr: str, actor: str, context: object) -> None:
        del actor, context
        self.calls.append(("arm", pr))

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


def _run_pass(labels: list[str]) -> list[tuple[str, str]]:
    """Run one merge pass on GitHub's open list; the calls it made."""
    github = _FakeGitHub(_github_pr(labels))
    service = MergeService(
        gateway=github,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        state=MergeState(),
    )
    service.run_once()
    return github.calls


def test_a_green_approved_own_pr_labelled_needs_human_gets_no_merge_call() -> None:
    """Criterion 1: the label holds the pull request; auto-merge is never armed."""
    calls = _run_pass(["needs:human"])

    assert ("arm", "5994") not in calls


def test_the_same_pr_without_the_label_is_merged() -> None:
    """Criterion 2: without the label the same pull request is armed, so the label is the hold."""
    calls = _run_pass([])

    assert ("arm", "5994") in calls
