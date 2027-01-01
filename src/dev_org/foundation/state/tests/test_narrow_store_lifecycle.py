"""The lifecycle, the handover and the snapshot ask only for the records they use.

Issue #2949: the lifecycle uses issues, attempts, reservations and events,
the handover uses attempts and events, and the snapshot reads only issues.
Each test runs them on a stand-in that offers those operations and nothing
else, so reaching for another kind of record fails with a missing operation.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, get_protocol_members
from unittest.mock import create_autospec

from dev_org.adapters.agents.protocol import AgentAdapter
from dev_org.core.delivery.attempts.handover import HandoverRecords, HandoverService
from dev_org.core.run.machines.snapshot import SnapshotService
from dev_org.foundation.state.models import Checkpoint, Task
from dev_org.foundation.state.store import (
    AttemptStore,
    EventStore,
    InMemoryStore,
    ReservationStore,
    TaskStore,
)
from dev_org.model.board.lifecycle import IN_PROGRESS, LifecycleRecords, TaskLifecycle

SRC = Path(__file__).resolve().parents[5] / "src" / "dev_org"


def _operations(*contracts: type) -> set[str]:
    """Every operation the contracts offer together."""
    return {name for contract in contracts for name in get_protocol_members(contract)}


def _only(kept: InMemoryStore, *contracts: type) -> Any:
    """A stand-in over ``kept`` with the operations of ``contracts`` and no others."""
    operations = {name: staticmethod(getattr(kept, name)) for name in _operations(*contracts)}
    return type("OnlyThese", (), operations)()


def _task(task_id: str) -> Task:
    return Task(id=task_id, organization_id="o-1", project_id="p-1", title=f"Fix {task_id}")


def _names_used(path: Path) -> set[str]:
    """Every name a file imports, reads or reaches through a module."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.alias):
            names.add(node.name)
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    return names


def test_the_three_services_do_not_take_the_whole_store() -> None:
    files = (
        "model/board/lifecycle.py",
        "core/delivery/attempts/handover.py",
        "core/run/machines/snapshot.py",
    )
    assert [name for name in files if "Store" in _names_used(SRC / name)] == []

    lifecycle_needs = _operations(TaskStore, AttemptStore, ReservationStore, EventStore)
    assert get_protocol_members(LifecycleRecords) == lifecycle_needs
    assert get_protocol_members(HandoverRecords) == _operations(AttemptStore, EventStore)
    assert SnapshotService.__init__.__annotations__["store"] == "TaskStore"


def test_an_issue_is_claimed_and_handed_over_on_only_the_records_used() -> None:
    kept = InMemoryStore()
    lifecycle = TaskLifecycle(_only(kept, TaskStore, AttemptStore, ReservationStore, EventStore))
    engine = create_autospec(AgentAdapter, instance=True)
    service = HandoverService(lifecycle=lifecycle, store=_only(kept, AttemptStore, EventStore))
    task = _task("t-1")
    checkpoint = Checkpoint(
        id="c-1",
        attempt_id="a-1",
        task_id="t-1",
        code_reference="devorg-t-1-fix@abc123",
        test_evidence=["the title test passed"],
        decisions=["keep the title short"],
        wait_conditions=["ci:sha:checks"],
        next_action="merge the PR",
    )

    claimed = lifecycle.dispatch(task)
    lifecycle.wait(task, wait_condition="ci:sha:checks", next_action="merge the PR")
    new_attempt = service.hand_over(
        task=task, checkpoint=checkpoint, engine=engine, engine_name="codex", agent_id="codex-1"
    )

    assert task.status == IN_PROGRESS
    assert [attempt.id for attempt in kept.attempts_for_task("t-1")] == [claimed.attempt_id, new_attempt]
    engine.continue_or_hand_over.assert_called_once_with(kept.get_attempt(new_attempt), checkpoint)
    assert [event.event_type for event in kept.events_for_task("t-1")] == [
        "task.dispatched",
        "task.waiting",
        "task.reprocessing",
        "task.handover",
    ]


def test_a_snapshot_is_taken_and_restored_on_only_the_issues() -> None:
    kept = InMemoryStore()
    tasks = [_task("t-1"), _task("t-2"), _task("t-3")]
    tasks[1].status = "Waiting"
    for task in tasks:
        kept.save_task(task)
    service = SnapshotService(store=_only(kept, TaskStore))

    restored = service.restore(service.take(), into=InMemoryStore(), old_service_lost_publishing=True)

    assert restored is not kept
    assert sorted(restored.all_tasks(), key=lambda task: task.id) == tasks
