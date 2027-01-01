"""Five services each work with the contract for one kind of record alone.

Issue #2927: the scheduler reads tasks, activation adds events, the session
registry keeps sessions, the node lease keeps reservations, and the memory
keeps lessons. Each runs here against a stand-in with only the operations of
its own contract, so reaching for another kind of record fails.
"""

from __future__ import annotations

import ast
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org.core import LeaseRefusedError, NodeLeaseService, TaskLifecycle
from dev_org.core.board.loop.scheduler import ReadyTasks, Scheduler
from dev_org.core.generation.switch.activation import ActivationEvents, ActivationService
from dev_org.core.run.sessions.session_registry import SessionRecords, SessionRegistry
from dev_org.foundation.state.models import Reservation, Task
from dev_org.foundation.state.store import InMemoryStore, ReservationStore
from dev_org.foundation.state.tests.test_comm_record_contracts import _KnowledgeOnly
from dev_org.foundation.state.tests.test_node_lease import FakeClock
from dev_org.foundation.state.tests.test_single_record_contracts import OnlyEvents, OnlySessions, OnlyTasks
from dev_org.foundation.support.knowledge import KnowledgeMemory, KnowledgeProposal
from dev_org.foundation.support.knowledge.memory import KnowledgeRecords

if TYPE_CHECKING:
    from collections.abc import Callable

SOURCE = Path(__file__).resolve().parents[5] / "src" / "dev_org"

#: Each service's file, and the one small contract its ``store`` is declared as.
CONTRACTS = {
    "core/board/loop/scheduler.py": "ReadyTasks",
    "core/generation/switch/activation.py": "ActivationEvents",
    "core/run/sessions/session_registry.py": "SessionRecords",
    "core/run/machines/node_lease.py": "ReservationStore",
    "foundation/support/knowledge/memory.py": "KnowledgeRecords",
}


class OnlyReservations:
    """The reservation operations of a store, with every other kind hidden.

    The lifecycle writes reservations of its own, so this shares its records.
    """

    def __init__(self, kept: InMemoryStore) -> None:
        self._kept = kept

    def save_reservation(self, reservation: Reservation) -> None:
        self._kept.save_reservation(reservation)

    def get_reservation(self, attempt_id: str) -> Reservation | None:
        return self._kept.get_reservation(attempt_id)

    def discard_reservation(self, attempt_id: str) -> None:
        self._kept.discard_reservation(attempt_id)


def _task() -> Task:
    """One ready task."""
    return Task(id="t-1", organization_id="o-1", project_id="p-1", title="a task")


def _schedule() -> None:
    """The scheduler picks the ready task."""
    task = _task()
    assert Scheduler(store=OnlyTasks(task)).next_ready("p-1") == task


def _activate() -> None:
    """Activation records a failed candidate."""
    log = OnlyEvents()
    ActivationService(store=log).fail_candidate(candidate_version="v2")
    assert [event.event_type for event in log.events] == ["candidate.failed"]


def _keep_a_session() -> None:
    """The registry issues a session, finds it and revokes it."""
    store = OnlySessions()
    registry = SessionRegistry(store=store)
    session = registry.register(
        actor_id="roy",
        actor_type="human",
        client_type="mcp",
        organization_id="o-1",
        project_id="p-1",
        role="owner",
    )
    assert registry.sessions_for("roy") == [session]
    assert registry.revoke(session.id)
    assert store.sessions[session.id].revoked


def _hold_a_lease() -> None:
    """A node renews its lease, and is refused once another node took over."""
    kept, clock, task = InMemoryStore(), FakeClock(), _task()
    lifecycle = TaskLifecycle(kept, clock)
    lease = NodeLeaseService(lifecycle=lifecycle, store=OnlyReservations(kept))
    held = lifecycle.dispatch(task, worker_id="node-a")

    clock.advance(minutes=10)
    renewed = lease.renew(held, node_id="node-a")
    assert renewed.lease_expires_at == clock() + timedelta(minutes=30)
    assert kept.get_reservation(held.attempt_id) == renewed

    clock.advance(minutes=45)
    taken = lease.take_over(task, node_id="node-b")
    assert lease.state(taken, node_id="node-b", ownership_number=taken.ownership_number).can_publish
    with pytest.raises(LeaseRefusedError, match="stale"):
        lease.renew(renewed, node_id="node-a")


def _remember_a_lesson() -> None:
    """The memory saves a lesson, finds it, and drops it once refuted."""
    memory = KnowledgeMemory(store=_KnowledgeOnly())
    tester = frozenset({"tester"})
    saved = memory.propose(
        KnowledgeProposal(
            scope="role",
            problem="the test is slow",
            approach="share the setup",
            task_id="t-1",
            responsible="worker-1",
            role_id="tester",
        )
    )
    assert memory.retrieve(roles=tester).role_records == [saved]
    memory.review(saved.id, status="refuted")
    assert memory.retrieve(roles=tester).role_records == []


def _operations(offered: type) -> set[str]:
    """The operations a contract or a stand-in offers."""
    return {name for name, value in vars(offered).items() if callable(value) and not name.startswith("_")}


@pytest.mark.parametrize(
    ("contract", "stand_in", "do_the_work"),
    [
        (ReadyTasks, OnlyTasks, _schedule),
        (ActivationEvents, OnlyEvents, _activate),
        (SessionRecords, OnlySessions, _keep_a_session),
        (ReservationStore, OnlyReservations, _hold_a_lease),
        (KnowledgeRecords, _KnowledgeOnly, _remember_a_lesson),
    ],
)
def test_each_service_works_with_only_its_own_contract(
    contract: type, stand_in: type, do_the_work: Callable[[], None]
) -> None:
    assert _operations(stand_in) == _operations(contract)
    do_the_work()


def _store_types(tree: ast.Module) -> list[str]:
    """What each ``store`` argument in a file is declared as."""
    return [
        ast.unparse(node.annotation)
        for node in ast.walk(tree)
        if isinstance(node, ast.arg) and node.arg == "store" and node.annotation
    ]


def _names(tree: ast.Module) -> set[str]:
    """The last part of every name a file imports, reads or reaches."""
    found = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    found |= {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    return found | {node.name for node in ast.walk(tree) if isinstance(node, ast.alias)}


def test_each_service_declares_only_its_own_contract() -> None:
    for name, contract in CONTRACTS.items():
        tree = ast.parse((SOURCE / name).read_text(encoding="utf-8"))
        assert _store_types(tree) == [contract], name
        assert "Store" not in _names(tree), name
