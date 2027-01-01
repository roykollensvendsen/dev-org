"""A PR returned three times for one conflict on one head is closed (issue #1956)."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from tests.test_board_loop import issue

from dev_org.adapters.gateway.github_sent_back import sent_back_source
from dev_org.adapters.gateway.tests.test_conflict_return_to_engine import FakeGitHub
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.merge.gate.review_retry import ReviewRetry
from dev_org.core.merge.steps.merge import MergeDecision, MergeState, MergeStatus, PullRequest
from dev_org.core.merge.steps.merge.arm_every import ArmEvery
from dev_org.core.merge.steps.merge.conflict_give_up import DELIVERY_LIMIT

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


class _GitHubInConflict(FakeGitHub):
    """GitHub with the real send-back step, and PR #7 (issue #42) in a conflict nothing resolves."""

    def resolve_conflict(self, *, pr: str) -> bool:
        del pr
        return False

    def conflict_hunks(self, *, pr: str) -> list[str]:
        del pr
        return [f"{MOVED}:10-14"]


class _Pass(ArmEvery):
    """The arming step with every helper stubbed so only a PR in conflict is seen."""

    def __init__(
        self, gateway: _Gateway | _GitHubInConflict, state: MergeState, at: datetime = START
    ) -> None:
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
    assert kinds.count("merge.conflict_returned") == 1  # one head is sent back once (issue #2889)
    assert gateway.returned == 1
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
    assert [kind for kind, _, _ in events].count("merge.conflict_returned") == 3  # once per head
    assert gateway.released == []


def _merge_pass(github: _GitHubInConflict, state: MergeState, main_sha: str) -> list[str]:
    """One merge pass over PR #7 on its current head; the event types it wrote."""
    step = _Pass(github, state)
    step.run_pass(PullRequest(number="7", branch="devorg/42-fix-it", head_sha=github.head), main_sha)
    return [kind for kind, _, _ in step.events]


def _next_look(github: _GitHubInConflict) -> list[str]:
    """The issues one look of the loop picks while ready PR #7 is open."""
    picked: list[str] = []
    held = replace(issue("42"), has_open_pr=True, has_ready_pr=True)
    loop = BoardLoop(
        fetch=lambda: [held],
        deliver=lambda chosen: picked.append(chosen.external_id),
        on_event=lambda *_: None,
    )
    loop.review_retry = ReviewRetry(source=sent_back_source(lambda: github))
    loop.run_once()
    return picked


def test_a_sent_back_pr_is_picked_next_and_not_sent_back_again_on_its_head() -> None:
    """Issue #2889: PR #2868 was sent back 19 times on one head, and its issue was never picked."""
    github = _GitHubInConflict(head="aaa111")
    state = MergeState(shadow_rounds=0)

    assert _merge_pass(github, state, "m1") == ["merge.conflict_returned"]
    assert _next_look(github) == ["42"]

    assert _merge_pass(github, state, "m2") == []  # main moved, the head did not
    assert len(github.comments["7"]) == 1
    assert github.labels["42"] == ["ready"]

    github.head = "bbb222"  # a push that still conflicts is a new send-back
    assert _merge_pass(github, state, "m3") == ["merge.conflict_returned"]
    assert len(github.comments["7"]) == 2


class _RefusedUpdate(_Pass):
    """A pass where GitHub names no conflict, but refuses to update the branch on main."""

    def _merge_status(self, pr: PullRequest) -> MergeStatus:
        del pr
        return MergeStatus(state="behind")

    def _rebase(self, pr: PullRequest) -> bool:
        del pr
        return False


def test_a_refused_update_of_a_sent_back_pr_is_written_once_per_head() -> None:
    gateway = _Gateway()
    state = MergeState(shadow_rounds=0)
    pr = PullRequest(number="1902", branch="devorg/1893-board-loop", head_sha="a1")
    written = []
    for main_sha in ("m1", "m2"):
        step = _RefusedUpdate(gateway, state)
        step.run_pass(pr, main_sha)
        written.append([kind for kind, _, _ in step.events])
    assert written == [["merge.rebase_blocked", "merge.conflict_returned"], []]
