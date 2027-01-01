"""Messages and knowledge keep to the shared contracts of their records (issue #2947).

Each kind of stored record has one shared contract in ``dev_org.foundation.state``. The
stand-ins here are cut from those contracts, so a service that starts using
another kind of record fails, whatever its own contract says.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast, get_protocol_members

import pytest

from dev_org.core.run.sessions import comm, message_channel
from dev_org.core.run.sessions.comm import SessionComms
from dev_org.core.run.sessions.message_channel import MessageChannel
from dev_org.foundation.state.models import ClientSession, Task
from dev_org.foundation.state.store import EventStore, InMemoryStore, KnowledgeStore, SessionStore
from dev_org.foundation.support.knowledge import memory
from dev_org.foundation.support.knowledge.memory import KnowledgeMemory, KnowledgeProposal

if TYPE_CHECKING:
    from types import ModuleType

    from dev_org.core.run.sessions.comm import CommsRecords
    from dev_org.foundation.support.knowledge.memory import KnowledgeRecords


def _operations(*contracts: type) -> set[str]:
    """The names of every operation the contracts offer."""
    return {name for contract in contracts for name in get_protocol_members(contract)}


def _only(store: InMemoryStore, *contracts: type) -> SimpleNamespace:
    """A stand-in with the operations of these contracts and no others."""
    return SimpleNamespace(**{name: getattr(store, name) for name in _operations(*contracts)})


def _names_the_whole_store(source: str) -> bool:
    """Whether a source file imports ``Store``, or reaches it through a module."""
    nodes = list(ast.walk(ast.parse(source)))
    imported = {alias.name for node in nodes if isinstance(node, ast.ImportFrom) for alias in node.names}
    reached = {node.attr for node in nodes if isinstance(node, ast.Attribute)}
    return "Store" in imported | reached


@pytest.mark.parametrize(
    ("module", "service", "contracts"),
    [
        (message_channel, MessageChannel, (EventStore,)),
        (memory, KnowledgeMemory, (KnowledgeStore,)),
        (comm, SessionComms, (SessionStore, EventStore, KnowledgeStore)),
    ],
)
def test_each_service_takes_only_the_records_it_uses(
    module: ModuleType, service: type, contracts: tuple[type, ...]
) -> None:
    """The file never names the whole store, and asks for its own kinds of record alone."""
    assert not _names_the_whole_store(Path(inspect.getfile(module)).read_text(encoding="utf-8"))

    taken = getattr(module, inspect.signature(service).parameters["store"].annotation)
    assert _operations(taken) <= _operations(*contracts)
    # Every kind it may use is one it does use, so the list above stays true.
    assert all(_operations(taken) & _operations(contract) for contract in contracts)


def test_a_message_reaches_the_inbox_with_only_three_kinds_of_record() -> None:
    """A message to a role is sent, and the session with that role reads it back."""
    narrow = _only(InMemoryStore(), SessionStore, EventStore, KnowledgeStore)
    assert not hasattr(narrow, "save_task")
    for session_id, role in (("s-dev", "developer"), ("s-test", "tester")):
        narrow.save_session(
            ClientSession(
                id=session_id,
                actor_id=f"{role}-agent",
                actor_type="agent",
                client_type="mcp",
                organization_id="o-1",
                project_id="p-1",
                role=role,
            )
        )
    comms = SessionComms(store=cast("CommsRecords", narrow))
    task = Task(
        id="t-1", organization_id="o-1", project_id="p-1", external_id="GH-1", title="a task", priority="P1"
    )

    sent = comms.send(task=task, from_role="developer", to_address="tester", text="Ready?", message_id="q-1")

    assert comms.inbox(session_id="s-test") == [sent]
    assert sent.payload["text"] == "Ready?"
    assert comms.inbox(session_id="s-dev") == []


def test_knowledge_is_saved_and_retrieved_with_only_knowledge_records() -> None:
    """A lesson is saved and found again by the role it was written for."""
    narrow = _only(InMemoryStore(), KnowledgeStore)
    assert not hasattr(narrow, "append_event")
    lessons = KnowledgeMemory(store=cast("KnowledgeRecords", narrow))

    saved = lessons.propose(
        KnowledgeProposal(
            scope="role",
            problem="the test is slow",
            approach="share the setup",
            task_id="t-1",
            responsible="worker-1",
            role_id="tester",
        )
    )

    assert lessons.retrieve(roles=frozenset({"tester"})).role_records == [saved]
    assert lessons.retrieve(roles=frozenset({"developer"})).role_records == []
