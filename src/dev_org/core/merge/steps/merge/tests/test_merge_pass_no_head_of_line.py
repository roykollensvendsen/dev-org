"""One conflicted PR never holds up the green ones behind it (issue #1604).

On 18 Dec from 15.00 to 15.13 (Oslo) five passes in a row said only "no
merge: #1187 not updated, handed to its engine". PR #1187 conflicted with
main; PR #1597 was green and clean behind it and was never named. The pass
now hands the conflicted PR back, goes on to the next one in the same pass,
and its reason names every PR it looked at.
"""

from __future__ import annotations

from dev_org.core.merge.steps.merge import MergePolicy, MergeService, MergeState
from dev_org.core.merge.steps.merge.tests.test_merge_gates import _pr, _StatusGateway

_DIRTY = {"state": "dirty", "failed_checks": []}
_CLEAN = {"state": "clean", "failed_checks": []}


class _FakeGitHub(_StatusGateway):
    """A fake GitHub reader: one PR in conflict, its engine takes it back."""

    def __init__(self, statuses: dict[str, dict[str, object]]) -> None:
        super().__init__(statuses)
        self.returned: list[str] = []

    def resolve_conflict(self, *, pr: str) -> bool:
        self.calls.append(("resolve", pr))
        return False

    def conflict_hunks(self, *, pr: str) -> list[str]:
        return [f"src/dev_org/core/merge.py @@ PR #{pr} and main both change one line"]

    def return_to_engine(self, *, pr: str, hunks: tuple[str, ...]) -> bool:
        self.returned.append(pr)
        return bool(hunks)


def _service(gateway: _FakeGitHub) -> MergeService:
    return MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
    )


def _armed(gateway: _FakeGitHub) -> list[str]:
    return [pr for name, pr in gateway.calls if name == "arm"]


def test_a_conflicted_pr_is_handed_back_and_the_green_one_behind_it_is_armed() -> None:
    gateway = _FakeGitHub({"1187": dict(_DIRTY), "1597": dict(_CLEAN)})
    service = _service(gateway)

    decision = service.run_once([_pr(number="1187"), _pr(number="1597")])

    assert gateway.returned == ["1187"]
    assert _armed(gateway) == ["1597"]
    assert decision.action == "arm"
    assert decision.pr == "1597"


def test_the_green_pr_is_armed_after_main_moved_and_the_conflict_was_offered() -> None:
    """A later pass, when the conflicted PR was handed back already, still arms."""
    gateway = _FakeGitHub({"1187": dict(_DIRTY), "1597": dict(_CLEAN)})
    service = _service(gateway)
    service.run_once([_pr(number="1187")])

    decision = service.run_once([_pr(number="1187"), _pr(number="1597")])

    assert _armed(gateway) == ["1597"]
    assert "#1187" in decision.reason


def test_the_reason_names_every_pr_the_pass_looked_at() -> None:
    gateway = _FakeGitHub({"1187": dict(_DIRTY), "1597": dict(_CLEAN)})
    service = _service(gateway)

    decision = service.run_once([_pr(number="1187"), _pr(number="1597")])

    assert "#1187" in decision.reason
    assert "#1597" in decision.reason
    assert "its engine" in decision.reason


def test_a_handed_back_pr_does_not_hide_the_pr_in_flight() -> None:
    gateway = _FakeGitHub({"1187": dict(_DIRTY), "1597": dict(_CLEAN)})
    service = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        state=MergeState(armed_pr="1597"),
    )

    decision = service.run_once([_pr(number="1187"), _pr(number="1597", auto_merge_armed=True)])

    assert "#1187" in decision.reason
    assert "its engine" in decision.reason
    assert "#1597" in decision.reason


def test_a_green_pr_held_by_a_gate_is_named_beside_the_handed_back_one() -> None:
    """When nothing is armed, the reason still names the PRs passed over and why."""
    gateway = _FakeGitHub({"1187": dict(_DIRTY), "1597": dict(_CLEAN)})
    service = _service(gateway)

    decision = service.run_once([_pr(number="1187"), _pr(number="1597", labels=frozenset({"needs:human"}))])

    assert _armed(gateway) == []
    assert "#1187" in decision.reason
    assert "its engine" in decision.reason
    assert "#1597" in decision.reason
    assert "needs:human" in decision.reason
