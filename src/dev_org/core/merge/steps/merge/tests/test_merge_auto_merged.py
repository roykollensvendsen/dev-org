"""The trace records merges GitHub's auto-merge made on its own (issue #4380).

Between 17:12 and 17:50 UTC on 25.12 GitHub merged four PRs the merge pass had
armed, and the trace held none of them: only the one PR the pass tracked got a
``pr.merged``. These tests arm three PRs against a fake GitHub, let GitHub merge
them, and prove each merge is written exactly once.
"""

from __future__ import annotations

import dataclasses

from dev_org.core.merge.steps.merge import MergePolicy, MergeService, MergeState, PullRequest
from dev_org.core.merge.steps.merge.auto_merged import AUTO_MERGE_ACTOR


def _pr(number: str) -> PullRequest:
    """One green, own, unprotected PR the merge gates pass."""
    return PullRequest(
        number=number,
        branch=f"devorg-t-GH-{number}-fix",
        author="dev-org-app[bot]",
        required_checks=True,
        review_present=True,
        approvals=1,
        updated_at="2026-12-25T17:00:00Z",
    )


class FakeGitHub:
    """Open PRs, arming, and the merge facts of a PR that left the open list."""

    def __init__(self, prs: list[PullRequest]) -> None:
        self.prs = {pr.number: pr for pr in prs}
        self.merged: dict[str, str] = {}

    def list_open_prs(self) -> list[dict[str, object]]:
        return [dataclasses.asdict(pr) for pr in self.prs.values()]

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "blocked", "failed_checks": []}

    def arm_auto_merge(self, *, pr: str, actor: str, context: object) -> None:
        del actor, context
        self.prs[pr] = dataclasses.replace(self.prs[pr], auto_merge_armed=True)

    def disarm_auto_merge(self, *, pr: str) -> None:
        self.prs[pr] = dataclasses.replace(self.prs[pr], auto_merge_armed=False)

    def merged_pull_request(self, *, pr: str) -> dict[str, object] | None:
        if pr not in self.merged:
            return {"merged": False}
        return {"merged": True, "merge_commit": self.merged[pr]}

    def main_head_sha(self) -> str:
        return "main"

    def auto_merge(self, pr: str) -> None:
        """GitHub merges an armed PR on its own."""
        del self.prs[pr]
        self.merged[pr] = f"sha-{pr}"


def _armed_three() -> tuple[FakeGitHub, MergeService, list[tuple[str, dict[str, object]]]]:
    """A service that armed PRs 4364, 4359 and 4371 in one pass, and its trace."""
    events: list[tuple[str, dict[str, object]]] = []
    github = FakeGitHub([_pr("4364"), _pr("4359"), _pr("4371")])
    service = MergeService(
        gateway=github,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        state=MergeState(shadow_rounds=0),
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    assert service.run_once().action == "arm"
    assert service.state.armed_pr == "4364"
    return github, service, events


def _merges(events: list[tuple[str, dict[str, object]]]) -> list[dict[str, object]]:
    return [payload for kind, payload in events if kind == "pr.merged"]


def test_a_pr_github_merged_on_its_own_gets_one_pr_merged() -> None:
    """Criterion 1: an armed PR GitHub merged is written with its merge commit and the actor."""
    github, service, events = _armed_three()
    github.auto_merge("4359")

    service.run_once()

    assert _merges(events) == [
        {
            "pr": "4359",
            "merge_commit": "sha-4359",
            "by": AUTO_MERGE_ACTOR,
            "rule": "green_complete_unprotected",
            "approved_by": "no approval needed",
        }
    ]


def test_a_merge_already_written_is_never_written_again() -> None:
    """Criterion 2: a later pass writes no second ``pr.merged`` for a recorded merge."""
    github, service, events = _armed_three()
    github.auto_merge("4359")
    service.run_once()

    service.run_once()
    service.run_once()

    assert [payload["pr"] for payload in _merges(events)] == ["4359"]


def test_the_tracked_pr_is_written_once_by_its_own_path() -> None:
    """Criterion 2: the tracked PR keeps its one ``pr.merged`` and gets no auto-merge copy."""
    github, service, events = _armed_three()
    github.auto_merge("4364")

    service.run_once()
    service.run_once()

    assert [(payload["pr"], payload["by"]) for payload in _merges(events)] == [("4364", "dev-org")]


def test_an_armed_pr_closed_without_merging_writes_nothing() -> None:
    """Criterion 1: only a merge the gateway confirms is written; a closed PR is only forgotten."""
    github, service, events = _armed_three()
    del github.prs["4371"]

    service.run_once()

    assert _merges(events) == []
    assert "4371" not in service.state.armed_open
