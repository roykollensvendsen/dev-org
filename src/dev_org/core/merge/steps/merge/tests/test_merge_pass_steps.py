"""One merge pass over a fixed set of pull requests (issue #2538).

The merge pass was split into named steps (gather, tend the one in flight,
release or repair, arm). This test pins what one pass does over a green, a
red, a conflicting, a draft and an already armed pull request, so the split
is proven to keep the same merges, skip reasons and records.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import cast

from dev_org.adapters.agents import quality_python
from dev_org.core.merge.steps.merge import (
    MergeDecision,
    MergeGateway,
    MergePolicy,
    MergeService,
    MergeState,
    PullRequest,
)
from dev_org.core.merge.steps.merge import service as merge_service


def _pr(number: str, **overrides: object) -> PullRequest:
    """One own pull request the gates otherwise pass."""
    base: dict[str, object] = {
        "number": number,
        "branch": f"devorg-t-GH-{number}-fix",
        "author": "dev-org-app[bot]",
        "required_checks": True,
        "strict_up_to_date": True,
        "review_present": True,
        "approvals": 1,
        "updated_at": "2020-01-01T00:00:00Z",
    }
    base.update(overrides)
    return PullRequest(**base)  # type: ignore[arg-type]


class _Gateway:
    """Records every rebase, arm and disarm, and reports a merge state per PR."""

    def __init__(self, statuses: dict[str, str]) -> None:
        self.statuses = statuses
        self.calls: list[tuple[str, str]] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return []

    def rebase_pr(self, *, pr: str) -> bool:
        self.calls.append(("rebase", pr))
        return True

    def arm_auto_merge(self, *, pr: str, actor: str, context: object) -> None:
        del actor, context
        self.calls.append(("arm", pr))

    def disarm_auto_merge(self, *, pr: str) -> None:
        self.calls.append(("disarm", pr))

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        state = self.statuses.get(pr, "clean")
        return {"state": state, "failed_checks": ["tests"] if state == "blocked" else []}

    def pr_merged(self, *, pr: str) -> bool:  # noqa: ARG002 - the service calls it by name
        return False

    def main_head_sha(self) -> str:
        return "main-1"


def _fixed_prs() -> list[PullRequest]:
    """Green, red, conflicting, draft and an armed one in flight."""
    return [
        _pr("11"),
        _pr("12"),
        _pr("13"),
        _pr("14", draft=True),
        _pr("15", auto_merge_armed=True),
    ]


def _service(gateway: _Gateway, state: MergeState, events: list[str] | None = None) -> MergeService:
    """A merge service on the recording double, never in shadow."""
    sink = [] if events is None else events
    return MergeService(
        gateway=cast("MergeGateway", gateway),
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        state=state,
        on_event=lambda kind, _payload: sink.append(kind),
    )


def _run(
    armed: str | None, statuses: dict[str, str]
) -> tuple[MergeDecision, _Gateway, MergeService, list[str]]:
    gateway = _Gateway(statuses)
    events: list[str] = []
    service = _service(gateway, MergeState(armed_pr=armed, last_main_sha="main-1"), events)
    decision = service.run_once(_fixed_prs())
    return decision, gateway, service, events


def test_a_pass_with_one_in_flight_keeps_its_merges_skips_and_records() -> None:
    """The armed PR that fell behind is updated and waited on; the green one is armed behind it."""
    decision, gateway, service, events = _run("15", {"12": "blocked", "13": "dirty", "15": "behind"})

    assert (decision.action, decision.pr) == ("arm", "11")
    assert gateway.calls == [("rebase", "15"), ("arm", "11")]
    assert service.state.armed_pr == "15"
    assert events == ["merge.updated", "merge.armed"]


def test_a_pass_whose_armed_pr_is_stuck_disarms_it_and_arms_the_next() -> None:
    """A conflicted armed PR is disarmed as stuck and the green one gets its turn."""
    decision, gateway, service, events = _run("15", {"12": "blocked", "13": "dirty", "15": "dirty"})

    assert (decision.action, decision.pr) == ("arm", "11")
    assert gateway.calls == [("disarm", "15"), ("arm", "11")]
    assert service.state.armed_pr == "11"
    assert events == ["merge.disarmed", "merge.armed"]


def test_a_pass_whose_armed_pr_merged_records_it_and_arms_the_green_one() -> None:
    """An armed PR no longer open is cleared and the pass goes on to arm."""
    prs = [pr for pr in _fixed_prs() if pr.number != "15"]
    gateway = _Gateway({"12": "blocked", "13": "dirty"})
    service = _service(gateway, MergeState(armed_pr="15", last_main_sha="main-1"))

    decision = service.run_once(prs)

    assert (decision.action, decision.pr) == ("arm", "11")
    assert gateway.calls == [("arm", "11")]
    assert service.state.armed_pr == "11"


#: The pass and the steps pulled out of it (issue #2538).
_PASS_STEPS = {
    "_run_once",
    "_gather_open_prs",
    "_main_moved",
    "_first_release",
    "_first_repair",
    "_tend_in_flight",
    "_tend_tracked",
    "_tend_other_armed",
}


def test_the_pass_and_its_steps_stay_within_complexity_ten() -> None:
    """Each step of the pass is measured the way the quality report measures it."""
    tree = ast.parse(Path(merge_service.__file__).read_text(encoding="utf-8"))
    measured = {
        node.name: quality_python.complexity(node)
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name in _PASS_STEPS
    }

    assert set(measured) == _PASS_STEPS
    assert {name: value for name, value in measured.items() if value > 10} == {}


def test_a_switched_off_service_does_nothing() -> None:
    gateway = _Gateway({})
    service = _service(gateway, MergeState(enabled=False))

    decision = service.run_once(_fixed_prs())

    assert decision.action == "disabled"
    assert gateway.calls == []
