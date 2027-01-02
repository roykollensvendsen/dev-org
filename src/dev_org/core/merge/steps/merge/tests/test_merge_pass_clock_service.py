"""Repairs and hand-backs made while arming are not counted as arming (issue #4404)."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from dev_org.core.merge.gate import merge_pass_clock
from dev_org.core.merge.gate.merge_timer import MergeTimer
from dev_org.core.merge.steps.merge import MergeGateway, MergePolicy, MergeService, make_merge_policy
from dev_org.core.merge.steps.merge.tests.test_merge_gates import _pr
from dev_org.core.merge.steps.merge.tests.test_merge_hands_conflicts_on import _ConflictGateway
from dev_org.core.merge.steps.merge.tests.test_merge_pass_clock import FakeClock
from dev_org.service.loop.loop_wiring import merge_pass, merge_step

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

    from dev_org.adapters.gateway.github import GitHubAdapter


class _SlowGitHub(_ConflictGateway):
    """GitHub refusing PR #1374's update: 2 s to ask, 90 s of failed repair, 5 s to send it back."""

    def __init__(self, clock: FakeClock) -> None:
        super().__init__(resolves=False)
        self.clock = clock

    def rebase_pr(self, *, pr: str) -> bool:
        self.clock.now += 2.0
        return super().rebase_pr(pr=pr)

    def resolve_conflict(self, *, pr: str) -> bool:
        self.clock.now += 90.0
        return super().resolve_conflict(pr=pr)

    def return_to_engine(self, *, pr: str, hunks: tuple[str, ...]) -> bool:
        self.clock.now += 5.0
        return super().return_to_engine(pr=pr, hunks=hunks)


def _timed_steps(clock: FakeClock, step: Callable[[], object]) -> dict[str, object]:
    """The record the merge timer writes for one pass of ``step``."""
    events: list[tuple[str, dict[str, object]]] = []
    MergeTimer(step, lambda kind, payload: events.append((kind, payload)), clock=clock).run_if_due()
    return dict(events)["merge.pass_timed"]


def test_the_loops_pass_counts_a_repair_and_hand_back_made_while_arming_apart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The loop's own merge step runs the real merge service on the gateway it chose itself."""
    clock = FakeClock()
    github = _SlowGitHub(clock)

    def pass_on_the_fake(_repo: str, *, gateway_type: Callable[..., MergeGateway], **_: object) -> object:
        service = MergeService(
            gateway=gateway_type(board=github, git=github, merge=github, policy=make_merge_policy()),
            policy=MergePolicy(require_branch_protection=False),
            shadow_rounds=0,
        )
        return lambda: service.run_once([_pr(number="1374")]).reason

    monkeypatch.setattr(merge_pass, "loop_merge_pass", pass_on_the_fake)
    monkeypatch.setattr(merge_step, "loop_red_sweep", lambda _board, _emit: lambda: None)
    step = merge_step.merge_step(
        "owner/repo",
        lambda _kind, _payload: None,
        lambda _repo: cast("GitHubAdapter", github),
        lambda _repo: github,
        lambda merge, _repo, _emit: merge,
    )

    timed = _timed_steps(clock, step)

    assert timed["steps"] == {"hand_back": 5.0, "conflict_repair": 90.0, "arm": 2.0}
    assert timed["slow_steps"] == [{"kind": "conflict_repair", "seconds": 90.0}]


def test_a_waiting_drafts_conflict_step_counts_its_hand_back_apart() -> None:
    clock = FakeClock()
    github = cast("GitHubAdapter", _SlowGitHub(clock))
    hand_on = merge_step.conflict_step_on(lambda: github, lambda _kind, _payload: None)

    timed = _timed_steps(clock, lambda: merge_pass_clock.timed("conflict_repair", hand_on)("1374"))

    assert timed["steps"] == {"conflict_repair": 90.0, "hand_back": 5.0}
