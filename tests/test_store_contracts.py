"""A core that takes only the record contracts it uses stores what the whole store did.

Issue #3164: the core services name only the small per-record contracts, and
their callers still pass the one store they hold. This test runs the same
scripted delivery twice, once handing the whole in-memory store and once
handing stand-ins that offer only the contracts each service names, and
compares the records left behind byte for byte.
"""

from __future__ import annotations

import itertools
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, get_protocol_members
from unittest.mock import create_autospec

from dev_org.agents.protocol import AgentAdapter
from dev_org.core.handover import HandoverService
from dev_org.core.lifecycle import TaskLifecycle
from dev_org.gateway.service import GatewayService
from dev_org.state import models
from dev_org.state.models import Checkpoint, Task
from dev_org.state.store import AttemptStore, EventStore, InMemoryStore, ReservationStore, TaskStore

if TYPE_CHECKING:
    import pytest

LIFECYCLE_CONTRACTS = (TaskStore, AttemptStore, ReservationStore, EventStore)
HANDOVER_CONTRACTS = (AttemptStore, EventStore)
NOON = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


class _FrozenClock(datetime):
    """The record models' clock, stopped at noon so two runs write the same bytes."""

    @classmethod
    def now(cls, tz: Any = None) -> datetime:
        return NOON.astimezone(tz)


def _only(kept: InMemoryStore, *contracts: type) -> Any:
    """A stand-in over ``kept`` with the operations of ``contracts`` and no others."""
    names = {name for contract in contracts for name in get_protocol_members(contract)}
    return type("OnlyThese", (), {name: staticmethod(getattr(kept, name)) for name in names})()


def _scripted_delivery(kept: InMemoryStore, *, narrow: bool) -> bytes:
    """Claim, park and hand over one issue, and return every record kept, as bytes."""
    lifecycle_store = _only(kept, *LIFECYCLE_CONTRACTS) if narrow else kept
    handover_store = _only(kept, *HANDOVER_CONTRACTS) if narrow else kept
    lifecycle = TaskLifecycle(lifecycle_store, clock=lambda: NOON)
    service = HandoverService(
        lifecycle=lifecycle, gateway=create_autospec(GatewayService, instance=True), store=handover_store
    )
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="Fix t-1")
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
    lifecycle.dispatch(task)
    lifecycle.wait(task, wait_condition="ci:sha:checks", next_action="merge the PR")
    engine = create_autospec(AgentAdapter, instance=True)
    service.hand_over(
        task=task, checkpoint=checkpoint, engine=engine, engine_name="codex", agent_id="codex-1"
    )
    records = (kept.tasks, kept.attempts, kept.reservations, kept.events)
    return repr(records).encode("utf-8")


def test_a_narrowed_core_still_records_what_the_whole_store_did(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(models, "datetime", _FrozenClock)
    written: list[bytes] = []
    for narrow in (False, True):
        counter = itertools.count()
        monkeypatch.setattr(uuid, "uuid4", lambda counter=counter: uuid.UUID(int=next(counter)))
        written.append(_scripted_delivery(InMemoryStore(), narrow=narrow))

    whole, narrowed = written
    assert b"task.handover" in whole
    assert narrowed == whole
