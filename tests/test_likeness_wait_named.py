"""A PR waiting for the likeness check is named as such when skipped (issue #1341).

The likeness wait reuses the ``needs:human`` hold, so on 17.12 the merge
message said PR #1337 was held back with ``needs:human`` although it had no
label at all. These tests run the hold and the merge gates on one waiting PR
and one PR the operator labelled ``needs:human``, and read both messages.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.merge import MergeService, MergeState
from dev_org.core.merge_pass import LIKENESS_WAIT_REASON, OPERATOR_HOLD_REASON, hold_for_likeness

if TYPE_CHECKING:
    from pathlib import Path


class FakeGitHub:
    """Two open PRs: one that changes the terminal view, one the operator holds."""

    def __init__(self) -> None:
        self.files = {"50": ["src/dev_org/tui/app.py"], "51": ["src/dev_org/core/board_loop.py"]}

    def list_open_prs(self) -> list[dict[str, object]]:
        base = {"author": "dev-org-app[bot]", "head_sha": "a1", "review_present": True, "approvals": 1}
        return [
            {**base, "number": "50", "branch": "devorg-t-GH-50-work", "labels": []},
            {**base, "number": "51", "branch": "devorg-t-GH-51-work", "labels": ["needs:human"]},
        ]

    def pr_files(self, *, pr: str) -> list[str]:
        return self.files[pr]

    def pr_file_changes(self, *, pr: str) -> list[dict[str, str]]:
        change = {"status": "modified", "patch": "@@ -1 +1 @@\n+x"}
        return [{"filename": name, **change} for name in self.files[pr]]

    def disarm_auto_merge(self, *, pr: str) -> None:
        del pr


def _reasons(tmp_path: Path) -> dict[str, str]:
    github = FakeGitHub()
    service = MergeService(gateway=github, state=MergeState(shadow_rounds=0))  # type: ignore[arg-type]
    snapshots = hold_for_likeness(github.list_open_prs(), github, None, tmp_path / "likeness.json")
    decisions = [service.evaluate(snapshot) for snapshot in snapshots]
    return {str(decision.pr): decision.reason for decision in decisions}


def test_likeness_held_pr_is_named_as_waiting_for_the_demo_comparison(tmp_path: Path) -> None:
    reason = _reasons(tmp_path)["50"]

    assert reason == LIKENESS_WAIT_REASON
    assert "waits for a person to compare it with the demo (likeness:ok)" in reason
    assert "needs:human" not in reason


def test_needs_human_pr_keeps_the_operator_message(tmp_path: Path) -> None:
    reason = _reasons(tmp_path)["51"]

    assert reason == OPERATOR_HOLD_REASON
    assert reason == "a PR the operator holds back with needs:human is never armed"


def test_needs_human_on_a_view_pr_keeps_the_operator_message() -> None:
    service = MergeService(gateway=FakeGitHub(), state=MergeState(shadow_rounds=0))  # type: ignore[arg-type]
    pr = {"number": "52", "labels": ["needs:human"], "needs_human": True, "waits_for_likeness": True}

    assert service.evaluate(pr).reason == OPERATOR_HOLD_REASON
