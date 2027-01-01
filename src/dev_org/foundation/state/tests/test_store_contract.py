"""One store contract, proved against both stores (issue #291).

Every test here runs twice: once on the in-memory store the tests use, and
once on the PostgreSQL store a hub uses. A difference between the two then
fails here, not in production. The PostgreSQL run skips with a reason when
no test database is reachable, as the other database tests do.
"""

from __future__ import annotations

import inspect
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Protocol, get_protocol_members

import _pg
import psycopg
import pytest

from dev_org.adapters.gateway.service import ExternalOperation
from dev_org.foundation.state import InMemoryStore, PostgresStore
from dev_org.foundation.state.models import (
    Attempt,
    CiWaitCondition,
    Event,
    KnowledgeRecord,
    Reservation,
    Task,
    TrackerRef,
)
from dev_org.foundation.state.operation_journal import StoreOperationJournal
from dev_org.foundation.state.store import (
    AttemptStore,
    EventStore,
    JournalStore,
    KnowledgeStore,
    ReservationStore,
    SessionStore,
    Store,
    TaskStore,
    WaitConditionStore,
)

if TYPE_CHECKING:
    from collections.abc import Iterator


class _BothStores(Store, JournalStore):
    """The type both stores satisfy: the store contract and the journal."""


@pytest.fixture(params=["memory", "postgres"])
def store(request: pytest.FixtureRequest, pg_test_dsn: str | None) -> Iterator[_BothStores]:
    """Each store in turn, empty; the PostgreSQL one only with a test database."""
    if request.param == "memory":
        yield InMemoryStore()  # type: ignore[misc]
        return
    if pg_test_dsn is None:
        pytest.skip("PostgreSQL is not reachable; skipping the PostgreSQL run of the contract")
    try:
        conn = psycopg.connect(pg_test_dsn)
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL is not reachable; skipping the PostgreSQL run of the contract")
    try:
        pg = PostgresStore(conn)
        _pg.wipe_connection(conn, expected=_pg.dbname_of(pg_test_dsn))
        yield pg  # type: ignore[misc]
    finally:
        conn.close()


#: Each small contract with the operations it holds; no operation is in two.
OPERATIONS: dict[type, set[str]] = {
    TaskStore: {"save_task", "get_task", "all_tasks", "ready_tasks"},
    AttemptStore: {"save_attempt", "get_attempt", "attempts_for_task"},
    ReservationStore: {"save_reservation", "get_reservation", "discard_reservation"},
    EventStore: {
        "append_event",
        "all_events",
        "events_for_task",
        "events_for_attempt",
        "events_after",
        "latest_seq",
    },
    SessionStore: {"save_session", "get_session", "sessions_for_actor", "sessions_for_role"},
    WaitConditionStore: {"save_wait_condition", "get_wait_condition"},
    KnowledgeStore: {"save_knowledge_record", "get_knowledge_record", "all_knowledge_records"},
}


def test_the_whole_contract_is_the_small_ones_together() -> None:
    for contract, operations in OPERATIONS.items():
        assert get_protocol_members(contract) == operations
    assert set(Store.__bases__) - {Protocol} == set(OPERATIONS)
    # Counted as a sum, so an operation held by two contracts shows here.
    assert len(get_protocol_members(Store)) == sum(map(len, OPERATIONS.values()))


@pytest.mark.parametrize("adapter", [InMemoryStore, PostgresStore])
@pytest.mark.parametrize("contract", OPERATIONS, ids=lambda contract: contract.__name__)
def test_both_stores_satisfy_each_small_contract(adapter: type, contract: type) -> None:
    """Needs no database: it compares each operation's arguments and result."""
    assert issubclass(adapter, contract)
    for name in OPERATIONS[contract]:
        offered = inspect.signature(getattr(adapter, name))
        assert offered == inspect.signature(getattr(contract, name)), name


def _task(task_id: str, *, priority: str = "P2", status: str = "Ready") -> Task:
    return Task(
        id=task_id,
        organization_id="o-1",
        project_id="p-1",
        external_id=f"GH-{task_id}",
        title=f"task {task_id}",
        priority=priority,  # type: ignore[arg-type]
        status=status,
    )


def _event(key: str, *, task_id: str = "t-1", attempt_id: str = "a-1") -> Event:
    return Event(
        id=f"ev-{key}",
        event_type="task.progress",
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        attempt_id=attempt_id,
        source="test",
        payload={"key": key},
    )


def _reservation(rid: str, number: int) -> Reservation:
    return Reservation(
        id=rid,
        attempt_id="a-1",
        worker_id="w",
        ownership_number=number,
        fencing_token=f"tok-{number}",
        lease_expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )


def test_a_task_is_found_again_and_replaced_by_its_id(store: _BothStores) -> None:
    assert store.get_task("t-1") is None
    store.save_task(_task("t-1"))
    store.save_task(_task("t-1", status="Blocked"))
    loaded = store.get_task("t-1")
    assert loaded is not None
    assert loaded.status == "Blocked"
    assert [t.id for t in store.all_tasks()] == ["t-1"]


def test_a_task_keeps_its_text_and_a_number_per_tracker(store: _BothStores) -> None:
    """Text and two trackers' numbers come back exactly as saved (issue #4557)."""
    task = _task("t-1").model_copy(
        update={
            "body": "## Why\n\nThe whole text.",
            "trackers": {
                "github": TrackerRef(number="4557", url="https://github.com/o/r/issues/4557"),
                "gitlab": TrackerRef(number="12"),
            },
        }
    )
    store.save_task(task)
    assert store.get_task("t-1") == task
    assert store.all_tasks() == [task]


def test_a_task_with_only_its_old_id_reads_it_as_its_github_number() -> None:
    """A task stored before trackers existed comes back with ``external_id`` as GitHub's number."""
    old = {"id": "t-1", "organization_id": "o", "project_id": "p", "external_id": "GH-7", "title": "x"}
    task = Task.model_validate(old)
    assert task.trackers == {"github": TrackerRef(number="GH-7")}
    assert task.body == ""


def test_ready_tasks_come_most_urgent_first(store: _BothStores) -> None:
    store.save_task(_task("t-low", priority="P2"))
    store.save_task(_task("t-high", priority="P0"))
    store.save_task(_task("t-done", priority="P0", status="Done"))
    assert [t.id for t in store.ready_tasks("p-1")] == ["t-high", "t-low"]


def test_attempts_are_listed_for_their_task(store: _BothStores) -> None:
    store.save_attempt(Attempt(id="a-1", task_id="t-1"))
    store.save_attempt(Attempt(id="a-2", task_id="t-1"))
    store.save_attempt(Attempt(id="a-3", task_id="t-2"))
    assert store.get_attempt("a-3") is not None
    assert sorted(a.id for a in store.attempts_for_task("t-1")) == ["a-1", "a-2"]


def test_a_reservation_is_replaced_then_discarded(store: _BothStores) -> None:
    store.save_reservation(_reservation("r-1", 1))
    store.save_reservation(_reservation("r-2", 2))
    current = store.get_reservation("a-1")
    assert current is not None
    assert current.ownership_number == 2
    store.discard_reservation("a-1")
    assert store.get_reservation("a-1") is None


def test_events_keep_their_order_and_sequence(store: _BothStores) -> None:
    assert store.latest_seq() == 0
    store.append_event(_event("1"))
    store.append_event(_event("2", attempt_id="a-2"))
    store.append_event(_event("3", task_id="t-2"))
    assert [e.id for e in store.all_events()] == ["ev-1", "ev-2", "ev-3"]
    assert [e.id for e in store.events_for_task("t-1")] == ["ev-1", "ev-2"]
    assert [e.id for e in store.events_for_attempt("a-2")] == ["ev-2"]
    assert store.latest_seq() == 3
    first = store.events_after(0, limit=10)[0]
    assert first.id == "ev-1"
    assert [e.id for e in store.events_after(1, limit=1)] == ["ev-2"]


def test_a_wait_condition_is_kept_per_task(store: _BothStores) -> None:
    store.save_wait_condition(
        CiWaitCondition(id="c-1", task_id="t-1", repo="r", sha="abc", check_name="checks", next_action="wait")
    )
    loaded = store.get_wait_condition("t-1")
    assert loaded is not None
    assert loaded.sha == "abc"
    assert store.get_wait_condition("t-2") is None


def test_a_knowledge_record_is_found_again(store: _BothStores) -> None:
    record = KnowledgeRecord(
        id="k-1",
        scope="project",
        project_id="p-1",
        problem="slow tests",
        approach="run in parallel",
        task_id="t-1",
        responsible="w-1",
    )
    store.save_knowledge_record(record)
    assert store.get_knowledge_record("k-1") == record
    assert [r.id for r in store.all_knowledge_records()] == ["k-1"]


def test_the_journal_finds_a_recorded_operation_by_its_key(store: _BothStores) -> None:
    journal = StoreOperationJournal(store=store)
    assert journal.get("op-1") is None
    journal.record(
        ExternalOperation(operation_key="op-1", actor="w", operation="create_pr", payload={"n": 1})
    )
    journal.record(
        {"operation_key": "op-1", "actor": "w", "operation": "create_pr", "payload": {}, "status": "done"}
    )
    found = journal.get("op-1")
    assert found is not None
    assert found["status"] == "done"  # a retry replaces the record, never duplicates it


def test_the_journal_lists_operations_of_one_kind(store: _BothStores) -> None:
    journal = StoreOperationJournal(store=store)
    journal.record(
        {"operation_key": "op-1", "actor": "w", "operation": "create_pr", "payload": {}, "status": "done"}
    )
    journal.record(
        {"operation_key": "op-2", "actor": "w", "operation": "create_pr", "payload": {}, "status": "done"}
    )
    journal.record(
        {"operation_key": "op-3", "actor": "w", "operation": "push", "payload": {}, "status": "done"}
    )
    keys = sorted(str(o["operation_key"]) for o in journal.recorded("create_pr"))
    assert keys == ["op-1", "op-2"]
    assert journal.recorded("merge") == []


def test_the_journal_refuses_an_operation_without_a_key(store: _BothStores) -> None:
    with pytest.raises(ValueError, match="operation_key"):
        StoreOperationJournal(store=store).record({"operation": "create_pr"})
