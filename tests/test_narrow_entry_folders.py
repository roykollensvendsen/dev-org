"""No file of the REST and MCP folders takes the whole record store (issue #4463).

``tests/test_narrow_store_entries.py`` reads the three service files. These tests
read every file of both folders, and count the files the quality measure excuses.
"""

from __future__ import annotations

import ast
import inspect
import pathlib
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, get_protocol_members

from dev_org.core.observe.quality.quality import history
from dev_org.entries.api import mcp, rest
from dev_org.entries.api.mcp.server import McpServer
from dev_org.entries.api.mcp.service import McpService
from dev_org.entries.api.rest.service import RestRecords, RestService
from dev_org.foundation.policy import PolicyEngine
from dev_org.foundation.state.models import Task
from dev_org.foundation.state.store import InMemoryStore, Store
from dev_org.service.journal import quality_reading
from dev_org.service.loop.service import EntryRecords

if TYPE_CHECKING:
    import pytest

FOLDERS = [pathlib.Path(str(entry.__file__)).parent for entry in (rest, mcp)]
#: The package root, three folders above an entry folder: entries/api/rest (ADR-DEV-047).
SRC = FOLDERS[0].parents[2]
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
    """A store holding one task that nobody has started."""
    store = InMemoryStore()
    then = datetime(2026, 12, 26, tzinfo=UTC)
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="fix the test")
    store.save_task(task.model_copy(update={"created_at": then, "updated_at": then}))
    return store


def _names(node: ast.AST) -> list[str]:
    """The names a node imports, reads, or quotes in code."""
    if isinstance(node, ast.ImportFrom):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.Constant):
        return [str(node.value).rsplit(".", 1)[-1]]
    return [str(getattr(node, "id", "")), str(getattr(node, "attr", ""))]


def test_no_file_of_either_entry_folder_names_the_whole_store() -> None:
    """Every file is read, so a new one beside the service is held to the rule too."""
    files = [path for folder in FOLDERS for path in sorted(folder.rglob("*.py"))]
    assert {
        "entries/api/rest/service.py",
        "entries/api/rest/socket_server.py",
        "entries/api/mcp/service.py",
        "entries/api/mcp/server.py",
    } <= {path.relative_to(SRC).as_posix() for path in files}
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        assert not any("Store" in _names(node) for node in ast.walk(tree)), path


def test_each_entry_asks_for_a_record_contract_with_fewer_operations_than_the_store() -> None:
    """Both services name a narrow contract for their records, never the whole store."""
    whole = set(get_protocol_members(Store))
    for service, contract in ((RestService, RestRecords), (McpService, EntryRecords)):
        named = inspect.signature(service.__init__).parameters["store"].annotation
        assert getattr(named, "__name__", named) == contract.__name__
        assert set(get_protocol_members(contract)) < whole


def test_the_quality_count_finds_no_entry_file_even_with_none_excused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The measure leaves the entry services out; counted like any file, they still add nothing."""
    monkeypatch.setattr(history, "STORE_ENTRIES", frozenset())
    adapter = quality_reading.adapter_for(SRC.parents[1])
    entries = [path for path in adapter.files(SRC) if path.parent in FOLDERS]
    facts = [adapter.read(SRC, path) for path in entries]
    assert {"entries/api/rest/service.py", "entries/api/mcp/service.py"} <= {fact.path for fact in facts}
    assert history.whole_store(facts) == []


def test_both_entries_answer_alike_and_store_alike_with_only_their_own_records() -> None:
    """The same questions over REST and MCP get the same answers and leave the same records."""
    policy = PolicyEngine(version="1.0", rules=[])
    rest_full, mcp_full = _full_store(), _full_store()
    over_rest: Any = RestService(store=_Only(rest_full, RestRecords), policy=policy)  # type: ignore[arg-type]
    service = McpService(store=_Only(mcp_full, EntryRecords), policy=policy)  # type: ignore[arg-type]
    over_mcp: Any = McpServer(service=service)

    delay = over_rest.queue_delay(OBSERVER, "t-1")
    assert delay["found"] is True
    assert delay == over_mcp.queue_delay(OBSERVER, "t-1")
    refusal = over_rest.perform_action(OBSERVER, "create_pr", "r", "t-1")
    assert refusal["allow"] is False
    assert refusal == over_mcp.perform_action(OBSERVER, "create_pr", "r", "t-1")

    assert rest_full.all_tasks() == mcp_full.all_tasks() == _full_store().all_tasks()
    kept = [[(e.event_type, e.payload) for e in full.all_events()] for full in (rest_full, mcp_full)]
    assert kept[0] == kept[1]
    assert [kind for kind, _payload in kept[0]] == ["access.refused"]
