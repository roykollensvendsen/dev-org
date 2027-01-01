"""A pull request held for a review stays seen, even in conflict (issue #5786).

On 29 Dec PR #5778 was held for a review, conflicted with main, and got
neither the ``needs:human`` label nor the conflict step, so it sat unseen.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from dev_org.core.merge.steps.merge import MergePolicy, MergeService, MergeState, PullRequest

if TYPE_CHECKING:
    from dev_org.core.merge.steps.merge import MergeGateway

CONFLICTED: dict[str, object] = {"state": "dirty", "failed_checks": []}
GREEN: dict[str, object] = {"state": "clean", "failed_checks": []}
RED: dict[str, object] = {"state": "blocked", "failed_checks": ["tests"]}


class _HeldBoard:
    """GitHub as the merge pass sees it: one PR, its merge state, labels and the conflict step."""

    def __init__(self, status: dict[str, object]) -> None:
        self.status = status
        self.labels: list[str] = []
        self.resolved: list[str] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return []

    def main_head_sha(self) -> str:
        return "main-1"

    def pr_merged(self, *, pr: str) -> bool:
        del pr
        return False

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        return self.status

    def rebase_pr(self, *, pr: str) -> bool:
        del pr
        return True

    def arm_auto_merge(self, *, pr: str, actor: str, context: object) -> None:
        del pr, actor, context
        msg = "a PR held for a review was armed"
        raise AssertionError(msg)

    def add_issue_label(self, external_id: str, label: str) -> None:
        del external_id
        self.labels.append(label)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id, body

    def resolve_conflict(self, *, pr: str) -> bool:
        self.resolved.append(pr)
        return True

    def conflict_hunks(self, *, pr: str) -> list[object]:
        del pr
        return []

    def return_to_engine(self, *, pr: str, hunks: object) -> bool:
        del pr, hunks
        return False


def _held_pr() -> PullRequest:
    """An own, green-checked, high-risk PR nobody has reviewed."""
    return PullRequest(
        number="5778",
        branch="devorg-t-GH-5766-owners",
        author="dev-org-app[bot]",
        risk="high",
        risk_rule="the path src/dev_org/foundation/policy/owner_only.py is high risk",
        head_sha="head-1",
        updated_at="2020-01-01T00:00:00Z",
    )


def _pass(board: _HeldBoard) -> list[tuple[str, dict[str, object]]]:
    """One merge pass over the held PR; the events it journalled."""
    events: list[tuple[str, dict[str, object]]] = []
    service = MergeService(
        gateway=cast("MergeGateway", board),  # the calls a merge pass makes
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        state=MergeState(),
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    service.run_once([_held_pr()])
    return events


def _kinds(events: list[tuple[str, dict[str, object]]]) -> list[str]:
    """The event types, in order."""
    return [kind for kind, _ in events]


def test_a_held_pr_gets_the_human_wait_label() -> None:
    """Criterion 1: the hold journals ``merge.review_needed`` and puts ``needs:human`` on."""
    board = _HeldBoard(GREEN)
    events = _pass(board)
    assert "merge.review_needed" in _kinds(events)
    assert board.labels == ["needs:human"]


def test_a_held_pr_in_conflict_is_labelled_and_handed_to_the_conflict_step() -> None:
    """Criteria 1 and 2: a conflict neither hides the hold nor skips the conflict step."""
    board = _HeldBoard(CONFLICTED)
    events = _pass(board)
    assert board.labels == ["needs:human"]
    assert board.resolved == ["5778"]
    assert ("merge.conflict_handed", {"pr": "5778", "step": "conflict"}) in events
    assert "merge.review_needed" in _kinds(events)


def test_a_held_pr_with_a_failed_check_is_not_put_before_the_owner() -> None:
    """A failed check still sends the PR to its engine first, unlabelled (issue #2679)."""
    board = _HeldBoard(RED)
    events = _pass(board)
    assert board.labels == []
    assert board.resolved == []
    assert "merge.review_needed" not in _kinds(events)
