"""One merge pass arms every PR that clears the gates (issue #1376).

On 17.12 the queue moved one PR every four to eight minutes while three more
green, gated PRs waited. Main no longer needs a PR up to date before it
merges, so these tests prove against a fake GitHub that one pass arms every
gated PR, names each PR it armed and passed over, and that switching merging
off still disarms every armed PR.
"""

from __future__ import annotations

import dataclasses

from dev_org.core.merge import MergePolicy, MergeService, MergeState, PullRequest


def _pr(number: str, **overrides: object) -> PullRequest:
    """One green, own, unprotected PR the merge gates pass."""
    base: dict[str, object] = {
        "number": number,
        "branch": f"devorg-t-GH-{number}-fix",
        "author": "dev-org-app[bot]",
        "required_checks": True,
        "review_present": True,
        "approvals": 1,
        "updated_at": "2026-12-17T13:00:00Z",
    }
    base.update(overrides)
    return PullRequest(**base)  # type: ignore[arg-type]


class FakeGitHub:
    """Open PRs and the arm and disarm operations, with no network."""

    def __init__(self, prs: list[PullRequest], states: dict[str, str] | None = None) -> None:
        self.prs = {pr.number: pr for pr in prs}
        self.states = states or {}
        self.calls: list[tuple[str, str]] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return [dataclasses.asdict(pr) for pr in self.prs.values()]

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        return {"state": self.states.get(pr, "blocked"), "failed_checks": []}

    def arm_auto_merge(self, *, pr: str, actor: str, context: object) -> None:
        del actor, context
        self.calls.append(("arm", pr))
        self.prs[pr] = dataclasses.replace(self.prs[pr], auto_merge_armed=True)

    def disarm_auto_merge(self, *, pr: str) -> None:
        self.calls.append(("disarm", pr))
        self.prs[pr] = dataclasses.replace(self.prs[pr], auto_merge_armed=False)

    def main_head_sha(self) -> str:
        return "main"


def _service(github: FakeGitHub) -> MergeService:
    return MergeService(
        gateway=github,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        state=MergeState(shadow_rounds=0),
    )


def test_one_pass_arms_all_three_gated_prs() -> None:
    """Criterion 1: three PRs that clear every gate are all armed in one pass."""
    github = FakeGitHub([_pr("1370"), _pr("1372"), _pr("966")])
    service = _service(github)

    decision = service.run_once(list(github.prs.values()))

    assert decision.action == "arm"
    assert [pr for kind, pr in github.calls if kind == "arm"] == ["1370", "1372", "966"]
    assert all(pr.auto_merge_armed for pr in github.prs.values())


def test_a_later_pass_arms_a_new_pr_while_others_are_in_flight() -> None:
    """Criterion 1: an armed PR still running checks no longer holds a new green PR."""
    github = FakeGitHub([_pr("1370", auto_merge_armed=True), _pr("1372")])
    service = _service(github)
    service.state.armed_pr = "1370"

    decision = service.run_once(list(github.prs.values()))

    assert decision.action == "arm"
    assert github.calls == [("arm", "1372")]
    assert service.state.armed_pr == "1370"


def test_the_pass_message_names_each_armed_and_passed_over_pr() -> None:
    """Criterion 2: the message names every PR armed and every PR passed over, with why."""
    github = FakeGitHub(
        [
            _pr("1370"),
            _pr("1371", branch="roy/by-hand"),
            _pr("1372"),
            _pr("1373"),
        ],
        states={"1373": "dirty"},
    )
    service = _service(github)

    reason = service.run_once(list(github.prs.values())).reason

    assert "armed auto-merge for PR #1370: risk low" in reason
    assert "armed auto-merge for PR #1372: risk low" in reason
    assert "#1371 (a PR on a branch dev-org did not open is never merged)" in reason
    assert "#1373 (" in reason
    assert "passed over" in reason
    assert ("arm", "1371") not in github.calls
    assert ("arm", "1373") not in github.calls


def test_switching_merging_off_disarms_every_armed_pr() -> None:
    """Criterion 3: ``dev-org merge --off`` disarms each of several armed PRs."""
    github = FakeGitHub([_pr("1370"), _pr("1372"), _pr("966"), _pr("1380", branch="roy/by-hand")])
    service = _service(github)
    service.run_once(list(github.prs.values()))

    disarmed = service.disable()

    assert sorted(disarmed) == ["1370", "1372", "966"]
    assert not any(pr.auto_merge_armed for pr in github.prs.values())
    assert service.state.enabled is False
    assert service.state.armed_pr is None
