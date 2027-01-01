"""A merge by dev-org leaves one merged comment on its issue (GIT-R23, issue #5833).

A test double of the gateway holds one open, green pull request that closes
issue #50. The merge service arms it, the double merges it, and the next
passes must write exactly one merged comment and one ``pr.merged`` event,
both naming who merged, the rule and who approved.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

from dev_org.core.merge.steps.merge import MergePolicy, MergeService, MergeState, PullRequest

_NOW = datetime(2026, 12, 29, 9, 20, tzinfo=UTC)

#: The longest line a comment may hold (BOARD-R7).
_LINE_LIMIT = 80


class GatewayDouble:
    """One open pull request, its merge, and the comments on the issue it closes."""

    def __init__(self) -> None:
        self.open = {
            "5": PullRequest(
                number="5",
                branch="devorg-t-GH-50-fix",
                author="dev-org-app[bot]",
                required_checks=True,
                review_present=True,
                approvals=1,
                updated_at="2026-12-29T09:00:00Z",
            )
        }
        self.merged: dict[str, str] = {}
        self.comments: dict[str, list[str]] = {}

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{**dataclasses.asdict(pr), "body": "Closes #50"} for pr in self.open.values()]

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "blocked", "failed_checks": []}

    def arm_auto_merge(self, *, pr: str, actor: str, context: object) -> None:
        del actor, context
        self.open[pr] = dataclasses.replace(self.open[pr], auto_merge_armed=True)

    def merged_pull_request(self, *, pr: str) -> dict[str, object]:
        return {"merged": pr in self.merged, "merge_commit": self.merged.get(pr, "")}

    def main_head_sha(self) -> str:
        return "main"

    def issue_comments(self, external_id: str) -> list[str]:
        return list(self.comments.get(external_id, []))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.setdefault(external_id, []).append(body)

    def merge(self, pr: str) -> None:
        del self.open[pr]
        self.merged[pr] = "d94b6f0c0ffee"


def test_a_merge_leaves_one_merged_comment_and_event() -> None:
    """Criteria 1 to 3: one comment naming all three facts up top, one event, nothing twice."""
    gateway = GatewayDouble()
    events: list[tuple[str, dict[str, object]]] = []
    service = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        state=MergeState(shadow_rounds=0),
        on_event=lambda kind, payload: events.append((kind, payload)),
        now=lambda: _NOW,
    )
    service.run_once()
    gateway.merge("5")

    service.run_once()
    service.run_once()  # the second pass writes nothing again

    merges = [payload for kind, payload in events if kind == "pr.merged"]
    assert merges == [
        {
            "pr": "5",
            "merge_commit": "d94b6f0c0ffee",
            "by": "dev-org",
            "rule": "green_complete_unprotected",
            "approved_by": "no approval needed",
            "issue": "50",
        }
    ]
    [comment] = gateway.comments["50"]
    first_paragraph = comment.split("\n\n")[0].splitlines()
    assert first_paragraph == [
        "Merged by dev-org on 29 Dec at 09:20 UTC: pull request #5 is now on main.",
        "Rule: checks green, complete, not protected.",
        "Approved by: no approval needed.",
        "Needs you: nothing.",
    ]
    assert max(len(line) for line in comment.splitlines()) <= _LINE_LIMIT
    assert comment.rstrip().endswith("<!-- devorg:merged pr=5 -->")
