"""Messages and memory ask only for the kinds of record they use (issue #2933)."""

from __future__ import annotations

from dev_org.core.message_channel import MessageChannel
from dev_org.knowledge import KnowledgeMemory, KnowledgeProposal
from dev_org.state.models import Event, KnowledgeRecord, Task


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
