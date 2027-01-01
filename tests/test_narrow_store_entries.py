"""The REST and MCP entries ask only for the records they use (issue #3039).

The stand-in below offers the operations of one contract and nothing else, so
an entry that reached for another kind of record would fail with AttributeError.
"""

from __future__ import annotations

import ast
import pathlib
from annotationlib import Format, get_annotations
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast, get_protocol_members

from dev_org.core.run.sessions.comm import CommsRecords
from dev_org.entries.api.mcp import service as mcp_service
from dev_org.entries.api.mcp.service import McpService
from dev_org.entries.api.rest import service as rest_service
from dev_org.entries.api.rest.service import RestRecords, RestService
from dev_org.foundation.policy import PolicyEngine
from dev_org.foundation.state.models import Attempt, CiWaitCondition, ClientSession, Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.support import issued_tokens
from dev_org.foundation.support.identity import verify_identity
from dev_org.service.loop import service
from dev_org.service.loop.service import EntryRecords

if TYPE_CHECKING:
    from types import ModuleType

#: What explaining a queue delay and noting a refusal need, and no more.
ENTRY_OPERATIONS = {
    "all_tasks",
    "append_event",
    "attempts_for_task",
    "events_for_attempt",
    "events_for_task",
    "get_task",
    "get_wait_condition",
}

#: A person who may look but has no mandate to change anything.
OBSERVER = {
    "actor_id": "human-1",
    "actor_type": "human",
    "verified": True,
    "organization_id": "o-1",
    "project_id": "p-1",
    "role": "observer",
}


class _Only:
    """Offers the operations of one contract from a full store, and no other."""

    def __init__(self, full: InMemoryStore, contract: type) -> None:
        for name in get_protocol_members(contract):
            setattr(self, name, getattr(full, name))


def _full_store() -> InMemoryStore:
    """One running task that waits on a check, and a live session to write to."""
    started = datetime.now(UTC) - timedelta(minutes=10)
    store = InMemoryStore()
    store.save_task(Task(id="t-1", organization_id="o-1", project_id="p-1", title="fix the test"))
    store.save_attempt(Attempt(id="a-1", task_id="t-1", status="running", started_at=started))
    store.save_wait_condition(
        CiWaitCondition(
            id="w-1", task_id="t-1", repo="o/r", sha="abc", check_name="unit-check", next_action="merge"
        )
    )
    store.save_session(
        ClientSession(
            id="s-1",
            actor_id="agent-1",
            actor_type="agent",
            client_type="mcp",
            organization_id="o-1",
            project_id="p-1",
            role="watcher",
        )
    )
    store.append_event(
        Event(
            id="ev-1",
            event_type="task.progress",
            organization_id="o-1",
            project_id="p-1",
            task_id="t-1",
            attempt_id="a-1",
            source="acp",
            occurred_at=started,
            recorded_at=started,
            payload={},
        )
    )
    return store


def _names_the_whole_store(module: ModuleType) -> bool:
    """Whether a module imports ``Store``, or names it in code."""
    source = pathlib.Path(str(module.__file__)).read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        imported = [alias.name for alias in node.names] if isinstance(node, ast.ImportFrom) else []
        if "Store" in (*imported, getattr(node, "id", None), getattr(node, "attr", None)):
            return True
    return False


def _check_delay_and_refusal(delay: dict[str, Any], refusal: dict[str, Any]) -> None:
    """The delay names the check that is waited on, and the action was refused."""
    assert delay["found"] is True
    assert "unit-check" in str(delay)
    assert refusal["allow"] is False


def test_no_entry_names_the_whole_store() -> None:
    """Each entry takes a contract holding just its own operations and those of what it calls."""
    for module in (service, mcp_service, rest_service):
        assert not _names_the_whole_store(module), f"{module.__name__} names the whole Store"

    # The contract's name is read as text, since two of the files import it for types only.
    takes = [service.EntryService.__init__, McpService.__init__, RestService.__init__]
    contracts = [get_annotations(entry, format=Format.STRING)["store"] for entry in takes]
    assert contracts == ["EntryRecords", "EntryRecords", "RestRecords"]

    assert get_protocol_members(EntryRecords) == ENTRY_OPERATIONS
    messages = get_protocol_members(CommsRecords)
    assert get_protocol_members(RestRecords) == ENTRY_OPERATIONS | messages | {"events_after"}


def test_the_entries_work_with_only_their_own_records(tmp_path: pathlib.Path) -> None:
    """A delay, a refusal, an event read and a sent message need no other operation."""
    policy = PolicyEngine(version="1.0", rules=[])
    full = _full_store()

    fewest = cast("EntryRecords", _Only(full, EntryRecords))
    assert not hasattr(fewest, "all_events")
    mcp = McpService(store=fewest, policy=policy)
    person = verify_identity(OBSERVER)
    _check_delay_and_refusal(
        mcp.queue_delay(principal=person, task_id="t-1"),
        mcp.perform_action(principal=person, action="create_pr", resource="r", task_id="t-1"),
    )

    fewer = cast("RestRecords", _Only(full, RestRecords))
    assert not hasattr(fewer, "save_task")
    ledger = tmp_path / "issued-tokens.jsonl"
    rest = RestService(store=fewer, policy=policy, ledger=ledger)
    _check_delay_and_refusal(
        rest.queue_delay(OBSERVER, "t-1"), rest.perform_action(OBSERVER, "create_pr", "r", "t-1")
    )

    token = issued_tokens.issue("session", "s-1", path=ledger)
    sent = rest.send(token, {"task_id": "t-1", "to_address": "watcher", "text": "Which colour?"})
    assert [message["id"] for message in rest.inbox(token, "s-1")] == [sent["id"]]

    read = rest.events(token, after_seq=1)
    assert [event["event_type"] for event in read] == ["access.refused", "access.refused", "task.question"]
    assert [event["source"] for event in read[:2]] == ["mcp", "rest"]
