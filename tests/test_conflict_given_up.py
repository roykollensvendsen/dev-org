"""A PR returned three times for one conflict on one head is closed (issue #1956)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.merge import MergeDecision, MergeState, MergeStatus, PullRequest
from dev_org.core.merge.arm_every import ArmEvery
from dev_org.core.merge.conflict_give_up import DELIVERY_LIMIT

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

MOVED = "src/dev_org/core/board_loop.py"
START = datetime(2026, 12, 19, 21, 0, tzinfo=UTC)


@dataclass
class _Gateway:
    """A gateway whose conflict step never resolves and whose engine never fixes the PR."""

    returned: int = 0
    released: list[dict[str, str]] = field(default_factory=list)
    comments: list[tuple[str, str]] = field(default_factory=list)

    def resolve_conflict(self, *, pr: str) -> bool:
        del pr
        return False

    def conflict_hunks(self, *, pr: str) -> list[object]:
        del pr
        return [f"{MOVED}: <<<<<<<"]

    def return_to_engine(self, *, pr: str, hunks: Sequence[object]) -> bool:
        del pr, hunks
        self.returned += 1
        return True

    def pr_conflict(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"conflicting": [MOVED]}

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        self.released.append({"pr": pr, "branch": branch, "head_sha": head_sha, "issue": issue})
        return f"partial/{issue}/20261219T213000Z"

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


class _Pass(ArmEvery):
    """The arming step with every helper stubbed so only a PR in conflict is seen."""

    def __init__(self, gateway: _Gateway, state: MergeState, at: datetime = START) -> None:
        self.state = state
        self.gateway = gateway
        self.at = at
        self.events: list[tuple[str, dict[str, object], str]] = []

    def _now(self) -> datetime:
        return self.at

    def run_pass(self, pr: PullRequest, main_sha: str) -> MergeDecision:
        decision = MergeDecision(action="arm", reason="green", pr=pr.number)
        return self._arm_every([(pr, decision)], (None, set(), False), main_sha)

    def _merge_status(self, pr: PullRequest) -> MergeStatus:
        del pr
        return MergeStatus(state="dirty")

    def _record(self, event_type: str, payload: dict[str, object], message: str) -> None:
        self.events.append((event_type, payload, message))

    def _no_candidate(
        self,
        decisions: Sequence[tuple[PullRequest, MergeDecision]],
        stuck: set[str],
        passed_over: list[str],
        refused: Mapping[str, str],
    ) -> MergeDecision:
        del decisions, stuck, passed_over
        return MergeDecision(action="wait", reason="; ".join(f"{k}: {v}" for k, v in refused.items()))


def _replay(
    gateway: _Gateway, rounds: int, heads: Sequence[str] = ()
) -> list[tuple[str, dict[str, object], str]]:
    """Run ``rounds`` merge passes, a new main head each, through a stored and reread state."""
    state = MergeState(shadow_rounds=0)
    events: list[tuple[str, dict[str, object], str]] = []
    for number in range(rounds):
        if gateway.released:
            break  # a closed PR is no longer in the open list
        # A fresh process every round, one delivery limit apart, so each return was the engine's try.
        step = _Pass(gateway, MergeState.from_dict(state.to_dict()), START + number * DELIVERY_LIMIT)
        head = heads[number] if number < len(heads) else "c0ffee1902"
        pr = PullRequest(number="1902", branch="devorg/1893-board-loop", head_sha=head)
        step.run_pass(pr, f"m{number}")
        state = step.state
        events += step.events
    return events


def test_a_conflict_returned_three_times_frees_the_issue() -> None:
    gateway = _Gateway()
    events = _replay(gateway, 208)
    kinds = [kind for kind, _, _ in events]
    assert kinds.count("merge.conflict_returned") == 3
    assert gateway.returned == 3
    assert gateway.released == [
        {"pr": "1902", "branch": "devorg/1893-board-loop", "head_sha": "c0ffee1902", "issue": "1893"}
    ]
    given_up = [payload for kind, payload, _ in events if kind == "merge.conflict_given_up"]
    assert given_up == [
        {
            "pr": "1902",
            "head": "c0ffee1902",
            "files": [MOVED],
            "issue": "1893",
            "tag": "partial/1893/20261219T213000Z",
        }
    ]
    assert len(gateway.comments) == 1
    assert gateway.comments[0][0] == "1902"
    assert MOVED in gateway.comments[0][1]


def test_a_new_commit_starts_the_count_again() -> None:
    gateway = _Gateway()
    events = _replay(gateway, 6, heads=("a1", "a1", "b2", "b2", "b2", "c3"))
    assert [kind for kind, _, _ in events].count("merge.conflict_returned") == 6
    assert gateway.released == []
