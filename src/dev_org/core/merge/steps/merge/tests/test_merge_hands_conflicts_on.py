"""A PR the merge pass cannot update goes on to be resolved (issue #1397).

On 17 Dec the pass wrote "could not update #1374" on every pass for two
hours, and nothing sent the PR anywhere. Now the same pass hands it to the
conflict step, or back to its engine with the conflicting hunks.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.merge.steps.merge import MergePolicy, MergeService
from dev_org.core.merge.steps.merge.tests.test_merge_gates import _pr, _RefusingRebaseGateway
from dev_org.core.observe.watch.stall import watch as stall_watch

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
        return [f"src/dev_org/entries/tui/module.toml @@ PR #{pr} and main both add one import"]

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


class _DiagnosisBranchGateway(_ConflictGateway):
    """PR #3486 on 23 Dec: a diagnosis branch names no issue, so no engine takes it back."""

    def __init__(self) -> None:
        _RefusingRebaseGateway.__init__(self, {"3486": dict(_BEHIND)}, refused={"3486"})
        self.resolves, self.engine_takes = False, False
        self.returned = []
        self.labelled: list[tuple[str, str]] = []
        self.comments: list[str] = []

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labelled.append((external_id, label))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id
        self.comments.append(body)


def test_the_replayed_pr_3486_stall_hands_the_conflict_to_the_owner() -> None:
    gateway = _DiagnosisBranchGateway()
    pr = _pr(number="3486", branch="devorg/diagnosis-3475-stale-quality-test")

    decision = _service(gateway).run_once([pr])

    assert "handed to no step" not in decision.reason
    assert "#3486 not updated, handed to the owner (needs:human)" in decision.reason
    assert gateway.labelled == [("3486", "needs:human")]
    assert gateway.comments
    snapshot = {"number": 3486, "mergeable": "CONFLICTING", "needs_human": True}
    assert stall_watch.broken_rules([snapshot]) == []


class _EngineOnlyConflictGateway(_RefusingRebaseGateway):
    """GitHub for PR #4435: a conflict only its engine can fix, on a static main.

    The conflict step never resolves it and the engine takes it back but never
    pushes, so on a main head that stops moving the pass must keep counting the
    return and close the PR before the conflict rule names it (issue #4435).
    """

    def __init__(self) -> None:
        super().__init__({"4435": {"state": "dirty", "failed_checks": []}}, refused={"4435"})
        self.released: list[str] = []

    def resolve_conflict(self, *, pr: str) -> bool:
        del pr
        return False

    def conflict_hunks(self, *, pr: str) -> list[str]:
        del pr
        return ["src/dev_org/entries/tui/stats_models.py @@ PR #4435 and main both change one line"]

    def return_to_engine(self, *, pr: str, hunks: tuple[str, ...]) -> bool:
        del pr, hunks
        return True

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        del branch, head_sha
        self.released.append(pr)
        return f"partial/{issue}/20261226T000000Z"

    def pr_conflict(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"conflicting": ["src/dev_org/entries/tui/stats_models.py"]}


def _replayed_4435() -> _EngineOnlyConflictGateway:
    """One pass every thirty minutes on a main head that never moves.

    The replay advances the service's own clock so the delivery bound between
    returns really passes, which the stall-watch tests cannot do with the live
    adapter. PR #4435 never changes and main never moves.
    """
    gateway = _EngineOnlyConflictGateway()
    at = datetime(2026, 12, 26, 0, 0, tzinfo=UTC)

    class _Clocked(MergeService):
        def _now(self) -> datetime:
            return at

    service = _Clocked(
        gateway=gateway,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
    )
    pr = _pr(number="4435", branch="devorg/4435-stats-models", head_sha="h1")
    for minutes in (0, 30, 60, 90, 121):
        at = datetime(2026, 12, 26, 0, 0, tzinfo=UTC) + timedelta(minutes=minutes)
        service.run_once([pr])
    return gateway


def test_a_conflict_left_on_a_static_main_is_closed_before_the_rule_names_it() -> None:
    """Issue #4435: an engine that never pushes on a still main head is given up, not left two hours.

    PR #4435 sat in conflict for 121 minutes on a main head that stopped
    moving: the pass counted the return once and the same-head guard then only
    named it, so the give-up that closes it after three returns never fired.
    Now each return is counted again once the delivery bound passes, and the PR
    is released before the conflict-left rule's two hours.
    """
    gateway = _replayed_4435()

    assert gateway.released == ["4435"]
    # the released PR is no longer an open conflicted snapshot, so the rule holds
    assert stall_watch.broken_rules([]) == []
