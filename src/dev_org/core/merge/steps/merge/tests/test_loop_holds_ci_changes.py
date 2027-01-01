"""The loop's merge pass never arms a change to CI's workflow files (issue #1471)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.merge.gate import ci_hold_text
from dev_org.core.merge.gate.pr_risk import decided_risk
from dev_org.core.merge.steps.merge import MergeService, MergeStateStore, make_merge_policy
from dev_org.service.loop.loop_wiring import merge_pass

if TYPE_CHECKING:
    from pathlib import Path

WORKFLOW = ".github/workflows/checks.yml"

#: The loop's own snapshot builder, the seam this issue changes.
loop_snapshots = merge_pass.loop_merge_snapshots


class FakeAdapter:
    """The few board reads the loop's snapshot builder makes, for one green PR."""

    def __init__(self, paths: list[str]) -> None:
        self.paths = paths
        self.labelled: list[tuple[str, str]] = []
        self.armed: list[str] = []

    def branch_protection(self) -> dict[str, object]:
        return {"required_checks": True, "strict": False}

    def list_open_prs(self) -> list[dict[str, object]]:
        return [
            {
                "number": 1467,
                "title": "ci: run the checks",
                "body": "",
                "labels": [],
                "head": "devorg-1467",
                "branch": "devorg-1467",
                "draft": False,
                "checks": "success",
                "ci_status": "success",
                "mergeable": True,
                "merge_state": "CLEAN",
            }
        ]

    def pr_reviews(self, **_pr: object) -> list[dict[str, object]]:
        return [{"state": "APPROVED", "user": "reviewer", "body": ""}]

    def pr_files(self, **_pr: object) -> list[str]:
        return list(self.paths)

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labelled.append((external_id, label))

    def disarm_auto_merge(self, **_pr: object) -> None:
        return None

    def arm_auto_merge(self, *, pr: str, **_kwargs: object) -> None:
        self.armed.append(pr)

    def main_head_sha(self) -> str:
        return "main-sha"

    def pr_merged(self, **_pr: object) -> bool:
        return False

    def pr_merge_status(self, **_pr: object) -> dict[str, object]:
        return {}

    def rebase_pr(self, **_pr: object) -> None:
        return None


def test_loop_snapshots_set_risk_high_for_a_workflow_change() -> None:
    snapshot = loop_snapshots(FakeAdapter([WORKFLOW]))[0]
    assert snapshot["risk"] == "high"


def test_dev_org_merge_and_the_loop_share_one_risk_decision() -> None:
    assert decided_risk([WORKFLOW], [], "") == "high"
    assert decided_risk(["src/dev_org/cli.py"], [], "") != "high"


def test_a_workflow_change_is_held_and_labelled_for_the_operator() -> None:
    adapter = FakeAdapter([WORKFLOW])
    snapshot = loop_snapshots(adapter)[0]
    assert snapshot["needs_human"] is True
    assert snapshot["ci_hold"] is True
    assert adapter.labelled == [("1467", "needs:human")]


def test_other_changes_are_not_held() -> None:
    adapter = FakeAdapter(["src/dev_org/cli.py"])
    snapshot = loop_snapshots(adapter)[0]
    assert not snapshot.get("needs_human")
    assert adapter.labelled == []


def test_a_green_approved_workflow_change_stays_unarmed(tmp_path: Path) -> None:
    adapter = FakeAdapter([WORKFLOW])
    snapshots = loop_snapshots(adapter)
    gateway = GatewayService(
        board=adapter, git=adapter, merge=adapter, policy=make_merge_policy(), ownership=lambda: True
    )
    merge = MergeService(gateway=gateway, store=MergeStateStore(tmp_path / "merge.json"))
    decision = merge.run_once(snapshots)
    assert decision.action != "arm"
    assert adapter.armed == []
    text = ci_hold_text.waiting_text(decision.reason, snapshots)
    assert "PR #1467 changes CI's workflow files and waits for the operator" in text
