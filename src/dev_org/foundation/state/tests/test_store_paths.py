"""The in-memory store's read, write and refusal paths, pinned one by one (issue #2417).

The store contract (``test_store_contract.py``) proves the two stores alike;
the paths here were only reached on the way to something else: client
sessions, the kept dependency graph, copies handed out by the journal, and
the queue order among tasks of equal priority. Every test runs with the state
folder pointed at a temporary one, and checks the store wrote nothing there.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org.foundation.state import forms
from dev_org.foundation.state.models import ClientSession, Task
from dev_org.foundation.state.store import GraphStore, InMemoryStore, JournalStore, Store

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

T0 = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
def state_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temporary state folder, never the operator's own."""
    monkeypatch.setenv(forms.STATE_DIR_ENV, str(tmp_path / "state"))
    folder = forms.state_dir()
    assert folder == tmp_path / "state"
    return folder


@pytest.fixture
def store(state_folder: Path) -> Iterator[InMemoryStore]:
    """An empty store; afterwards, the state folder must still be untouched."""
    yield InMemoryStore()
    assert not state_folder.exists(), "the in-memory store must never write to the state folder"


def _session(sid: str, *, actor: str = "roy", role: str = "operator", minutes: int = 0) -> ClientSession:
    return ClientSession(
        id=sid,
        actor_id=actor,
        actor_type="human",
        client_type="dashboard",
        organization_id="o-1",
        project_id="p-1",
        role=role,
        created_at=T0 + timedelta(minutes=minutes),
    )


def _task(tid: str, priority: str, minutes: int) -> Task:
    return Task(
        id=tid,
        organization_id="o-1",
        project_id="p-1",
        external_id=f"GH-{tid}",
        title=tid,
        priority=priority,  # type: ignore[arg-type]
        status="Ready",
        created_at=T0 + timedelta(minutes=minutes),
    )


def test_the_store_offers_every_port_it_claims(store: InMemoryStore) -> None:
    assert isinstance(store, Store)
    assert isinstance(store, GraphStore)
    assert isinstance(store, JournalStore)


def test_a_session_is_found_again_and_replaced_by_its_id(store: InMemoryStore) -> None:
    assert store.get_session("s-1") is None
    store.save_session(_session("s-1", role="operator"))
    store.save_session(_session("s-1", role="reviewer"))
    found = store.get_session("s-1")
    assert found is not None
    assert found.role == "reviewer"


def test_an_actors_sessions_come_in_creation_order(store: InMemoryStore) -> None:
    store.save_session(_session("s-late", minutes=5))
    store.save_session(_session("s-early", minutes=1))
    store.save_session(_session("s-other", actor="bot", minutes=0))
    assert [s.id for s in store.sessions_for_actor("roy")] == ["s-early", "s-late"]
    assert store.sessions_for_actor("nobody") == []


def test_a_role_resolves_to_its_live_sessions_only(store: InMemoryStore) -> None:
    store.save_session(_session("s-live", minutes=2))
    store.save_session(_session("s-first", minutes=1))
    store.save_session(_session("s-revoked", minutes=0).model_copy(update={"revoked": True}))
    store.save_session(_session("s-elsewhere", role="reviewer"))
    assert [s.id for s in store.sessions_for_role("operator")] == ["s-first", "s-live"]


def test_the_dependency_graph_is_replaced_and_handed_out_as_a_copy(store: InMemoryStore) -> None:
    assert store.load_dependency_graph() == {}
    store.save_dependency_graph({1: (2, 3)})
    store.save_dependency_graph({4: (5,)})
    loaded = store.load_dependency_graph()
    assert loaded == {4: (5,)}
    loaded[9] = (1,)
    assert store.load_dependency_graph() == {4: (5,)}


def test_the_journal_hands_out_copies_and_keeps_its_own(store: InMemoryStore) -> None:
    written: dict[str, object] = {"operation_key": "k-1", "operation": "open_pr", "result": "PR #1"}
    store.save_operation(written)
    written["result"] = "changed after saving"
    found = store.get_operation("k-1")
    assert found is not None
    assert found["result"] == "PR #1"
    found["result"] = "changed after reading"
    listed = store.operations_of("open_pr")
    assert [o["result"] for o in listed] == ["PR #1"]
    assert store.get_operation("missing") is None
    assert store.operations_of("merge_pr") == []


@pytest.mark.parametrize("operation", [{}, {"operation_key": ""}, {"operation_key": None}])
def test_the_journal_refuses_every_empty_key(store: InMemoryStore, operation: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="operation_key"):
        store.save_operation(operation)
    assert store.operations == {}


def test_equal_priorities_queue_the_oldest_task_first(store: InMemoryStore) -> None:
    store.save_task(_task("t-p2-new", "P2", 3))
    store.save_task(_task("t-p2-old", "P2", 1))
    store.save_task(_task("t-p1", "P1", 5))
    assert [t.id for t in store.ready_tasks("p-1")] == ["t-p1", "t-p2-old", "t-p2-new"]
    assert store.ready_tasks("p-other") == []


def test_discarding_a_reservation_nobody_holds_changes_nothing(store: InMemoryStore) -> None:
    store.discard_reservation("a-none")
    assert store.get_reservation("a-none") is None


def test_events_after_the_end_or_with_no_room_are_empty(store: InMemoryStore) -> None:
    assert store.events_after(0, limit=5) == []
    assert store.latest_seq() == 0
