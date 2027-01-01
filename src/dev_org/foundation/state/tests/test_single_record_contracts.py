"""Four small services each ask only for the one kind of record they use.

Issue #2936: the scheduler reads ready tasks, the session registry keeps
sessions, and activation and the agent message adapter add events. Each
test store below offers one kind of record and nothing else, so a service
that reaches for another kind fails with a missing operation.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from dev_org.adapters.gateway.outside_agents.a2a import A2AAdapter, AgentCard
from dev_org.core.board.loop.scheduler import Scheduler
from dev_org.core.generation.switch.activation import ActivationService
from dev_org.core.run.sessions.session_registry import SessionRegistry
from dev_org.foundation.state.models import ClientSession, Event, Task
from dev_org.foundation.support.identity import IdentityDeniedError

SOURCE = Path(__file__).resolve().parents[5] / "src" / "dev_org"
SERVICES = (
    "core/board/loop/scheduler.py",
    "core/run/sessions/session_registry.py",
    "core/generation/switch/activation.py",
    "adapters/gateway/outside_agents/a2a.py",
)


class OnlyTasks:
    """A store with task operations and no other kind of record."""

    def __init__(self, *tasks: Task) -> None:
        self.tasks = tasks

    def ready_tasks(self, project_id: str) -> list[Task]:
        return [task for task in self.tasks if task.project_id == project_id]


class OnlySessions:
    """A store with session operations and no other kind of record."""

    def __init__(self) -> None:
        self.sessions: dict[str, ClientSession] = {}

    def save_session(self, session: ClientSession) -> None:
        self.sessions[session.id] = session

    def get_session(self, session_id: str) -> ClientSession | None:
        return self.sessions.get(session_id)

    def sessions_for_actor(self, actor_id: str) -> list[ClientSession]:
        return [session for session in self.sessions.values() if session.actor_id == actor_id]


class OnlyEvents:
    """A store with event operations and no other kind of record."""

    def __init__(self) -> None:
        self.events: list[Event] = []

    def append_event(self, event: Event) -> None:
        self.events.append(event)


def _schedule_one_task() -> None:
    """The scheduler picks and counts the ready task."""
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="t-1")
    scheduler = Scheduler(store=OnlyTasks(task))

    assert scheduler.next_ready("p-1") == task
    assert scheduler.status("p-1")["production_ready"] == 1


def _keep_and_revoke_one_session() -> None:
    """The registry issues, finds, verifies and revokes a session."""
    registry = SessionRegistry(store=OnlySessions())
    session = registry.register(
        actor_id="roy",
        actor_type="human",
        client_type="mcp",
        organization_id="o-1",
        project_id="p-1",
        role="owner",
    )
    claims: dict[str, object] = {
        "actor_id": "roy",
        "actor_type": "human",
        "organization_id": "o-1",
        "project_id": "p-1",
        "role": "owner",
        "verified": True,
        "session_id": session.id,
    }

    assert registry.sessions_for("roy") == [session]
    assert registry.verify(claims).actor_id == "roy"
    assert registry.revoke(session.id)
    with pytest.raises(IdentityDeniedError, match="revoked"):
        registry.verify(claims)


def test_the_scheduler_and_registry_need_one_kind_of_record():
    _schedule_one_task()
    _keep_and_revoke_one_session()


def test_activation_needs_only_events():
    activation_log = OnlyEvents()
    ActivationService(store=activation_log).fail_candidate(candidate_version="v2")

    assert [event.event_type for event in activation_log.events] == ["candidate.failed"]


def test_the_a2a_gateway_needs_only_the_event_contract():
    message_log = OnlyEvents()
    adapter = A2AAdapter(store=message_log)
    adapter.connect(AgentCard(agent_id="ext-1", name="external helper"))
    answer_id = adapter.send_task(agent_id="ext-1", task_id="t-1", message="please verify")
    adapter.answer(answer_id=answer_id, task_id="t-1", text="verified")

    assert [event.event_type for event in message_log.events] == ["a2a.task_sent", "a2a.answer"]
    assert "InMemoryStore" not in _names_used(SOURCE / "adapters" / "gateway" / "outside_agents" / "a2a.py")


def _names_used(path: Path) -> set[str]:
    """Every name a file imports, reads or reaches through a module."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.alias | ast.Name):
            names.add(node.name if isinstance(node, ast.alias) else node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    return names


@pytest.mark.parametrize("service", SERVICES)
def test_the_single_record_services_do_not_take_the_whole_store(service: str):
    assert "Store" not in _names_used(SOURCE / service)
