"""The loop's merge pass reaches the send-back step through its gateway (issue #1468).

The pass is handed a ``GatewayService`` wrapped around the GitHub adapter,
not the adapter itself. The wrapper did not forward ``return_to_engine``, so
every pass ended "handed to no step" although the adapter could send the PR
back. These tests build the pass exactly as the loop's service does.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.merge.steps.merge import MergeService, MergeState, MergeStateStore, make_merge_policy
from dev_org.core.merge.steps.merge.tests.test_merge_gates import _pr, _RefusingRebaseGateway
from dev_org.model.contracts.adapter_contracts.conflict import ConflictHandOff

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

_BEHIND = {"state": "behind", "failed_checks": []}


class _SendingBackAdapter(_RefusingRebaseGateway):
    """A merge adapter that refuses PR #1187's update and can send it back, like GitHub's."""

    def __init__(self) -> None:
        super().__init__({"1187": dict(_BEHIND)}, refused={"1187"})
        self.returned: list[tuple[str, tuple[object, ...]]] = []

    def conflict_hunks(self, *, pr: str) -> list[str]:
        """One hunk, as the trial rebase finds it (issue #1498: no send-back without hunks)."""
        del pr
        return ["src/dev_org/entries/commands/stats/__init__.py:10-16"]

    def return_to_engine(self, *, pr: str, hunks: Sequence[object]) -> bool:
        self.returned.append((pr, tuple(hunks)))
        return True


def _loop_pass(adapter: _RefusingRebaseGateway, tmp_path: Path) -> list[str]:
    """Run one merge pass wired as ``service.py`` wires it; return the event types written."""
    events: list[str] = []
    gateway = GatewayService(
        board=adapter,  # type: ignore[arg-type]
        git=adapter,  # type: ignore[arg-type]
        merge=adapter,  # type: ignore[arg-type]
        policy=make_merge_policy(),
        ownership=lambda: True,
    )
    store = MergeStateStore(tmp_path / "merge.json")
    store.save(MergeState(shadow_rounds=0))  # the loop is past its shadow period
    service = MergeService(
        gateway=gateway,
        store=store,
        on_event=lambda event_type, _payload: events.append(event_type),
    )
    service.run_once([_pr(number="1187")])
    return events


def test_the_loop_pass_sends_a_conflicted_pr_back_through_the_gateway(tmp_path: Path) -> None:
    adapter = _SendingBackAdapter()

    events = _loop_pass(adapter, tmp_path)

    assert "merge.conflict_returned" in events
    assert "merge.conflict_unplaced" not in events
    assert [pr for pr, _ in adapter.returned] == ["1187"]


def test_without_the_send_back_step_the_pass_still_writes_unplaced(tmp_path: Path) -> None:
    adapter = _RefusingRebaseGateway({"1187": dict(_BEHIND)}, refused={"1187"})

    events = _loop_pass(adapter, tmp_path)

    assert "merge.conflict_unplaced" in events
    assert "merge.conflict_returned" not in events


def test_the_gateway_wrapper_offers_the_declared_conflict_contract() -> None:
    adapter = _RefusingRebaseGateway({}, refused=set())
    gateway = GatewayService(
        board=adapter,  # type: ignore[arg-type]
        git=adapter,  # type: ignore[arg-type]
        merge=adapter,  # type: ignore[arg-type]
        policy=make_merge_policy(),
    )

    assert isinstance(gateway, ConflictHandOff)
    assert gateway.resolve_conflict(pr="1") is False
    assert tuple(gateway.conflict_hunks(pr="1")) == ()
    assert gateway.return_to_engine(pr="1", hunks=()) is False
