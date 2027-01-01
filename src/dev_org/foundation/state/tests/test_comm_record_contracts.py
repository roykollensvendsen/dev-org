"""Messages and memory ask only for the kinds of record they use (issue #2933)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.run.sessions.comm import SessionComms
from dev_org.core.run.sessions.message_channel import MessageChannel
from dev_org.foundation.state.models import ClientSession, Event, KnowledgeRecord, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.support.knowledge import KnowledgeMemory, KnowledgeProposal

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[5]

#: The files that send messages and remember lessons.
SOURCES = (
    "src/dev_org/core/run/sessions/message_channel.py",
    "src/dev_org/core/run/sessions/comm.py",
    "src/dev_org/foundation/support/knowledge/memory.py",
)

#: The times a record is stamped with, which differ between two runs.
CLOCK_FIELDS = {"occurred_at", "recorded_at", "registered_at"}


class _EventsOnly:
    """A store that offers the message channel's event operations and no others."""

    def __init__(self) -> None:
        """Start with an empty log."""
        self.events: list[Event] = []

    def append_event(self, event: Event) -> None:
        """Append an event to the log."""
        self.events.append(event)

    def events_for_task(self, task_id: str) -> list[Event]:
        """The events of one task, in order."""
        return [event for event in self.events if event.task_id == task_id]


class _KnowledgeOnly:
    """A store that offers the knowledge operations and no others."""

    def __init__(self) -> None:
        """Start with nothing learned."""
        self.records: dict[str, KnowledgeRecord] = {}

    def save_knowledge_record(self, record: KnowledgeRecord) -> None:
        """Keep a record under its ID."""
        self.records[record.id] = record

    def get_knowledge_record(self, record_id: str) -> KnowledgeRecord | None:
        """The record with that ID, or None."""
        return self.records.get(record_id)

    def all_knowledge_records(self) -> list[KnowledgeRecord]:
        """Every record that is kept."""
        return list(self.records.values())


class _CommsOnly(_EventsOnly, _KnowledgeOnly):
    """A store with the events, sessions and knowledge the primitives use, and no more."""

    def __init__(self) -> None:
        """Start with nothing stored."""
        _EventsOnly.__init__(self)
        _KnowledgeOnly.__init__(self)
        self.sessions: dict[str, ClientSession] = {}

    def all_events(self) -> list[Event]:
        """Every event, oldest first."""
        return list(self.events)

    def get_session(self, session_id: str) -> ClientSession | None:
        """The session with that ID, or None."""
        return self.sessions.get(session_id)

    def sessions_for_role(self, role: str) -> list[ClientSession]:
        """The live sessions of a role."""
        return [s for s in self.sessions.values() if s.role == role and not s.revoked]


def _session(session_id: str, role: str) -> ClientSession:
    """One live session that holds a role."""
    return ClientSession(
        id=session_id,
        actor_id=f"{role}-agent",
        actor_type="agent",
        client_type="mcp",
        organization_id="o-1",
        project_id="p-1",
        role=role,
    )


def _cooperate(comms: SessionComms) -> dict[str, object]:
    """Ask, answer and share one lesson, and return the evidence of it."""
    return comms.cooperate(
        task=_task(),
        asker_role="developer",
        asker_session_id="s-dev",
        answerer_role="tester",
        answerer_session_id="s-test",
        question="Ready?",
        answer="Yes.",
        knowledge_problem="the test is slow",
        knowledge_approach="share the setup",
    )


def _stored(records: Sequence[BaseModel]) -> list[dict[str, object]]:
    """Everything the records hold but the time they were written."""
    return [record.model_dump(exclude=CLOCK_FIELDS) for record in records]


def _task() -> Task:
    """The task the messages belong to."""
    return Task(
        id="t-1", organization_id="o-1", project_id="p-1", external_id="GH-1", title="a task", priority="P1"
    )


def test_the_message_channel_needs_only_events() -> None:
    """A question and its answer are sent and read back with event operations alone."""
    store = _EventsOnly()
    channel = MessageChannel(store=store)
    task = _task()

    channel.ask(task=task, from_role="developer", to_role="tester", text="Ready?", message_id="q-1")
    channel.answer(
        task=task,
        from_role="tester",
        to_role="developer",
        text="Yes.",
        question_id="q-1",
        message_id="a-1",
    )

    read_back = channel.messages(task.id)
    assert [(e.event_type, e.payload["text"], e.causation_id) for e in read_back] == [
        ("task.question", "Ready?", None),
        ("task.answer", "Yes.", "q-1"),
    ]
    assert read_back == store.events


def test_the_memory_needs_only_knowledge_records() -> None:
    """A lesson is saved, found and reviewed with knowledge operations alone."""
    store = _KnowledgeOnly()
    memory = KnowledgeMemory(store=store)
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

    assert store.records == {saved.id: saved}
    assert memory.retrieve(roles=tester).role_records == [saved]

    memory.review(saved.id, status="refuted")
    assert memory.retrieve(roles=tester).role_records == []
    assert store.records[saved.id].status == "refuted"


def _imports(source: Path) -> set[str]:
    """The full name of everything a source file imports."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def test_messages_and_memory_do_not_take_the_whole_store() -> None:
    """No file here imports the whole store, and a full exchange stores the same records."""
    for name in SOURCES:
        whole_store = {
            n for n in _imports(ROOT / name) if f"{n}.".startswith("dev_org.foundation.state.store.")
        }
        assert whole_store == set(), name

    narrow, whole = _CommsOnly(), InMemoryStore()
    for session in (_session("s-dev", "developer"), _session("s-test", "tester")):
        narrow.sessions[session.id] = session
        whole.save_session(session)

    assert _cooperate(SessionComms(store=narrow)) == _cooperate(SessionComms(store=whole))

    assert _stored(narrow.all_events()) == _stored(whole.all_events())
    assert _stored(narrow.all_knowledge_records()) == _stored(whole.all_knowledge_records())
    assert [event.id for event in whole.all_events()] == ["ev-msg-developer-t-1-q", "ev-msg-tester-t-1-a"]
    assert [record.problem for record in whole.all_knowledge_records()] == ["the test is slow"]
