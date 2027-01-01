"""The merge pass leaves a pull request a person opened alone (issue #5776).

DEL-R10 and GIT-R22: dev-org changes only what it created. A green, non-draft
pull request on a branch dev-org did not open is neither rebased nor merged,
even when its author armed GitHub's auto-merge, and the pass says why.
"""

from __future__ import annotations

from dev_org.core.merge.steps.merge import MergePolicy, MergeService, MergeState, PullRequest

#: A branch only dev-org's own record opens.
OWN_BRANCH = "devorg-t-GH-11-fix"
#: A branch a person opened on GitHub.
PERSONS_BRANCH = "roy/free-shipping"


class _RecordingGateway:
    """A stand-in GitHub that records every operation the pass makes on a PR."""

    def __init__(self, state: str) -> None:
        self.state = state
        self.calls: list[tuple[str, str]] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return []

    def main_head_sha(self) -> str:
        return "new"

    def pr_merged(self, *, pr: str) -> bool:
        self.calls.append(("pr_merged", pr))
        return False

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        self.calls.append(("status", pr))
        return {"state": self.state, "failed_checks": []}

    def rebase_pr(self, *, pr: str) -> bool:
        self.calls.append(("rebase", pr))
        return True

    def arm_auto_merge(self, *, pr: str, actor: str, context: object) -> None:
        del actor, context
        self.calls.append(("arm", pr))

    def disarm_auto_merge(self, *, pr: str) -> None:
        self.calls.append(("disarm", pr))

    def merge_pr(self, *, pr: str, **_: object) -> bool:
        self.calls.append(("merge", pr))
        return True

    def acted_on(self) -> set[str]:
        """The PRs the pass changed: rebased, armed, disarmed or merged."""
        return {pr for kind, pr in self.calls if kind in {"rebase", "arm", "disarm", "merge"}}


def _pr(branch: str, *, armed: bool = False) -> PullRequest:
    """One green, non-draft, reviewed PR the gates otherwise pass."""
    return PullRequest(
        number="11",
        branch=branch,
        author="someone",
        required_checks=True,
        review_present=True,
        approvals=1,
        main_sha="new",
        auto_merge_armed=armed,
    )


def _pass(gateway: _RecordingGateway, *, armed_pr: str | None = None) -> MergeService:
    """A merge pass after main moved, so every candidate is rebased before it is armed."""
    return MergeService(
        gateway=gateway,  # type: ignore[arg-type] - records the pass calls under test
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        state=MergeState(last_main_sha="old", armed_pr=armed_pr),
    )


def test_a_persons_green_pr_is_neither_rebased_nor_merged() -> None:
    """AC1: behind main and green, a person's PR is left exactly as it is."""
    gateway = _RecordingGateway("behind")

    _pass(gateway).run_once([_pr(PERSONS_BRANCH)])

    assert gateway.acted_on() == set()


def test_a_persons_armed_pr_is_never_tended() -> None:
    """AC1: a person who armed their own auto-merge gets no rebase, disarm or merge from dev-org."""
    for state in ("behind", "clean", "dirty"):
        gateway = _RecordingGateway(state)

        _pass(gateway, armed_pr="11").run_once([_pr(PERSONS_BRANCH, armed=True)])

        assert gateway.acted_on() == set(), state


def test_a_persons_pr_is_skipped_as_not_opened_by_dev_org() -> None:
    """AC2: the pass names the skip reason of a PR dev-org did not open."""
    gateway = _RecordingGateway("clean")
    service = _pass(gateway)

    decision = service.evaluate(_pr(PERSONS_BRANCH))
    reason = service.run_once([_pr(PERSONS_BRANCH)]).reason

    assert (decision.action, decision.reason) == ("skip", "not opened by dev-org")
    assert "#11 (not opened by dev-org)" in reason


def test_an_own_green_pr_is_still_rebased_and_armed() -> None:
    """AC3: a PR dev-org's record names as its own is merged as before."""
    gateway = _RecordingGateway("behind")

    decision = _pass(gateway).run_once([_pr(OWN_BRANCH)])

    assert decision.action == "arm"
    acted = [call for call in gateway.calls if call[0] in {"rebase", "arm"}]
    assert acted == [("rebase", "11"), ("arm", "11")]


def test_an_own_armed_pr_that_fell_behind_is_still_updated() -> None:
    """AC3: tending an armed own PR is unchanged."""
    gateway = _RecordingGateway("behind")

    decision = _pass(gateway, armed_pr="11").run_once([_pr(OWN_BRANCH, armed=True)])

    assert decision.action == "wait"
    assert ("rebase", "11") in gateway.calls
