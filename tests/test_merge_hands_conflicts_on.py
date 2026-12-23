"""A PR the merge pass cannot update goes on to be resolved (issue #1397).

On 17 Dec the pass wrote "could not update #1374" on every pass for two
hours, and nothing sent the PR anywhere. Now the same pass hands it to the
conflict step, or back to its engine with the conflicting hunks.
"""

from __future__ import annotations

from tests.test_merge_gates import _pr, _RefusingRebaseGateway

from dev_org.core.merge import MergePolicy, MergeService

_BEHIND = {"state": "behind", "failed_checks": []}


class _ConflictGateway(_RefusingRebaseGateway):
    def __init__(self, *, resolves: bool, engine_takes: bool = True) -> None:
        super().__init__({"1374": dict(_BEHIND)}, refused={"1374"})
        self.resolves = resolves
        self.engine_takes = engine_takes
        self.returned: list[tuple[str, tuple[str, ...]]] = []

    def resolve_conflict(self, *, pr: str) -> bool:
        self.calls.append(("resolve", pr))
        return self.resolves

    def conflict_hunks(self, *, pr: str) -> list[str]:
        return [f"src/dev_org/tui/module.toml @@ PR #{pr} and main both add one import"]

    def return_to_engine(self, *, pr: str, hunks: tuple[str, ...]) -> bool:
        self.returned.append((pr, hunks))
        return self.engine_takes


def _service(gateway: _ConflictGateway) -> MergeService:
    return MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
    )


def test_an_unupdatable_pr_is_handed_to_the_conflict_step_in_one_pass() -> None:
    gateway = _ConflictGateway(resolves=True)
    service = _service(gateway)

    decision = service.run_once([_pr(number="1374")])

    assert ("resolve", "1374") in gateway.calls
    assert gateway.returned == []
    assert decision.action == "skip"
    assert "#1374" in decision.reason
    assert "conflict step" in decision.reason


def test_an_unresolved_conflict_goes_back_to_its_engine_with_the_hunks() -> None:
    gateway = _ConflictGateway(resolves=False)
    service = _service(gateway)

    service.run_once([_pr(number="1374")])

    assert len(gateway.returned) == 1
    pr, hunks = gateway.returned[0]
    assert pr == "1374"
    assert hunks
    assert "module.toml" in hunks[0]


class _NoHunksGateway(_ConflictGateway):
    """PR #3183 on 23 Dec: the update was refused and the trial rebase read no hunk."""

    def __init__(self) -> None:
        _RefusingRebaseGateway.__init__(self, {"3183": dict(_BEHIND)}, refused={"3183"})
        self.resolves, self.engine_takes = False, True
        self.returned = []

    def conflict_hunks(self, *, pr: str) -> list[str]:
        del pr
        return []


def test_the_replayed_pr_3183_stall_hands_the_conflict_to_its_engine() -> None:
    gateway = _NoHunksGateway()

    decision = _service(gateway).run_once([_pr(number="3183")])

    assert [pr for pr, _hunks in gateway.returned] == ["3183"]
    assert "#3183 not updated, handed to its engine" in decision.reason
    assert "handed to no step" not in decision.reason


def test_the_pass_names_the_pr_and_its_step_not_could_not_update() -> None:
    gateway = _ConflictGateway(resolves=False)
    service = _service(gateway)

    decision = service.run_once([_pr(number="1374")])

    assert "could not update" not in decision.reason
    assert "#1374" in decision.reason
    assert "its engine" in decision.reason


def test_the_replayed_pr_3255_stall_hands_the_same_head_to_its_engine_again() -> None:
    """Issue #3271: PR #3255 sat an hour with its engine on one head, only counted."""
    from datetime import UTC, datetime, timedelta

    gateway = _ConflictGateway(resolves=False)
    service = _service(gateway)
    pr = _pr(number="3255", head_sha="abc3255")
    clock = [datetime(2026, 12, 23, 6, 1, tzinfo=UTC)]
    service._now = lambda: clock[0]  # type: ignore[method-assign]

    first = service._place_refused(pr)
    clock[0] += timedelta(minutes=5)
    inside = service._place_refused(pr)
    clock[0] += timedelta(minutes=55)
    after_hour = service._place_refused(pr)

    assert (first, inside) == ("its engine", "its engine earlier, on this same head")
    assert after_hour == "its engine"
    assert [number for number, _hunks in gateway.returned] == ["3255", "3255"]
