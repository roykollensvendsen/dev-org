"""Handover, node lease and snapshot each hold only the records they use.

Issue #2969: the handover uses attempts and events, the node lease uses
reservations, and the snapshot uses tasks. The general guard in
``test_architecture_store_contracts`` refuses the whole ``Store`` in every such
file; the first test here names these three.
"""

from __future__ import annotations

from datetime import timedelta

from dev_org.core import NodeLeaseService, SnapshotService, TaskLifecycle
from dev_org.foundation.state.store import InMemoryStore, TaskStore
from dev_org.foundation.state.tests.test_architecture_store_contracts import SRC, _line_taking_the_whole_store
from dev_org.foundation.state.tests.test_narrow_store_lifecycle import _only, _task
from dev_org.foundation.state.tests.test_node_lease import FakeClock
from dev_org.foundation.state.tests.test_single_record_services import OnlyReservations

NARROWED = (
    "core/delivery/attempts/handover.py",
    "core/run/machines/node_lease.py",
    "core/run/machines/snapshot.py",
)


def test_none_of_the_three_services_names_the_whole_store() -> None:
    taking = {
        name: _line_taking_the_whole_store((SRC / name).read_text(encoding="utf-8")) for name in NARROWED
    }

    assert taking == dict.fromkeys(NARROWED)


def test_a_lease_is_renewed_on_a_store_of_only_reservations() -> None:
    clock = FakeClock()
    kept = InMemoryStore()
    lifecycle = TaskLifecycle(kept, clock=clock)
    lease = NodeLeaseService(lifecycle=lifecycle, store=OnlyReservations(kept))
    held = lifecycle.dispatch(_task("t-1"), worker_id="node-a")

    renewed = lease.renew(held, node_id="node-a", lease_minutes=90)

    assert renewed.lease_expires_at == clock() + timedelta(minutes=90)
    assert renewed.lease_expires_at != held.lease_expires_at
    assert renewed.fencing_token == held.fencing_token
    assert kept.get_reservation(held.attempt_id) == renewed


def test_a_snapshot_of_only_tasks_restores_the_same_tasks() -> None:
    tasks = [_task("t-1"), _task("t-2")]
    tasks[1].status = "Waiting"
    kept = InMemoryStore()
    for task in tasks:
        kept.save_task(task)
    service = SnapshotService(store=_only(kept, TaskStore))

    restored = service.restore(service.take(), into=InMemoryStore(), old_service_lost_publishing=True)

    assert restored is not kept
    assert sorted(restored.all_tasks(), key=lambda task: task.id) == tasks
