"""One test suite of the store contract, run against every store (issue #291).

dev-org keeps its durable state behind one contract (``Store``) with two
stores: an in-memory one for tests and a PostgreSQL one for the hub. Before
this suite each had its own tests, so a difference between them showed up
only in production. Every test here runs once per store; the PostgreSQL run
skips with a reason when no database is reachable, as the other
real-database tests do.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import _pg
import psycopg
import pytest

from dev_org.state import PostgresStore
from dev_org.state.models import Attempt, CiWaitCondition, Event, KnowledgeRecord, Reservation, Task
from dev_org.state.operation_journal import StoreOperationJournal
from dev_org.state.store import InMemoryStore, Store

if TYPE_CHECKING:
    from collections.abc import Iterator

T0 = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture(params=["memory", "postgres"])
def store(request: pytest.FixtureRequest) -> Iterator[Store]:
    """Each store that keeps the contract, the PostgreSQL one on a wiped database."""
    if request.param == "memory":
        yield InMemoryStore()
        return
    dsn = request.getfixturevalue("pg_test_dsn")
    if dsn is None:
        pytest.skip("PostgreSQL is not reachable; the contract runs on the in-memory store only")
    conn = psycopg.connect(dsn)
    try:
        pg = PostgresStore(conn)
        _pg.wipe_connection(conn, expected=_pg.dbname_of(dsn))
        yield pg
    finally:
        conn.close()


def _task(task_id: str, *, priority: str = "P2", status: str = "Ready", age: int = 0) -> Task:
    return Task(
        id=task_id,
        organization_id="o-1",
        project_id="p-1",
        external_id=f"GH-{task_id}",
        title=f"task {task_id}",
        priority=priority,  # type: ignore[arg-type]
        status=status,
        created_at=T0 + timedelta(minutes=age),
    )


def _event(event_id: str, *, task_id: str = "t-1", attempt_id: str | None = None) -> Event:
    return Event(
        id=event_id,
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        attempt_id=attempt_id,
        event_type="test.event",
        source="test",
    )


def test_both_stores_keep_the_contract(store: Store) -> None:
    """Each store answers every operation the contract names."""
    assert isinstance(store, Store)


def test_a_saved_task_is_found_again_and_replaced_by_id(store: Store) -> None:
    """Saving the same task ID twice keeps one task, the newer version."""
    assert store.get_task("t-1") is None
    store.save_task(_task("t-1"))
    store.save_task(_task("t-1", status="InProgress"))
    found = store.get_task("t-1")
    assert found is not None
    assert found.status == "InProgress"
    assert [t.id for t in store.all_tasks()] == ["t-1"]


def test_ready_tasks_come_most_urgent_first_then_oldest(store: Store) -> None:
    """The queue order is priority first, then creation time; other states are left out."""
    store.save_task(_task("low", priority="P2", age=0))
    store.save_task(_task("urgent-new", priority="P0", age=5))
    store.save_task(_task("urgent-old", priority="P0", age=1))
    store.save_task(_task("busy", priority="P0", status="InProgress"))
    assert [t.id for t in store.ready_tasks("p-1")] == ["urgent-old", "urgent-new", "low"]
    assert store.ready_tasks("other-project") == []


def test_attempts_are_listed_for_their_task(store: Store) -> None:
    """An attempt is found by ID and listed under its own task only."""
    store.save_attempt(Attempt(id="a-1", task_id="t-1"))
    store.save_attempt(Attempt(id="a-2", task_id="t-2"))
    assert store.get_attempt("a-1") is not None
    assert [a.id for a in store.attempts_for_task("t-1")] == ["a-1"]


def test_a_reservation_is_replaced_and_discarded(store: Store) -> None:
    """One reservation per attempt; discarding it leaves none."""
    for number in (1, 2):
        store.save_reservation(
            Reservation(
                id=f"r-{number}",
                attempt_id="a-1",
                worker_id="w",
                ownership_number=number,
                fencing_token=f"fence-{number}",
                lease_expires_at=T0 + timedelta(hours=1),
            )
        )
    found = store.get_reservation("a-1")
    assert found is not None
    assert found.ownership_number == 2
    store.discard_reservation("a-1")
    assert store.get_reservation("a-1") is None


def test_events_keep_their_order_and_sequence(store: Store) -> None:
    """The log is read back in append order, by task, by attempt and after a sequence."""
    assert store.latest_seq() == 0
    store.append_event(_event("e-1", attempt_id="a-1"))
    store.append_event(_event("e-2", task_id="t-2"))
    store.append_event(_event("e-3", attempt_id="a-1"))
    assert [e.id for e in store.all_events()] == ["e-1", "e-2", "e-3"]
    assert [e.id for e in store.events_for_task("t-1")] == ["e-1", "e-3"]
    assert [e.id for e in store.events_for_attempt("a-1")] == ["e-1", "e-3"]
    assert store.latest_seq() == 3
    assert [e.id for e in store.events_after(1, limit=1)] == ["e-2"]


def test_a_wait_condition_is_kept_per_task(store: Store) -> None:
    """A task's wait condition is found again and replaced by the newer one."""
    for sha in ("aaa", "bbb"):
        store.save_wait_condition(
            CiWaitCondition(
                id=f"w-{sha}", task_id="t-1", repo="o/r", sha=sha, check_name="ci", next_action="merge"
            )
        )
    found = store.get_wait_condition("t-1")
    assert found is not None
    assert found.sha == "bbb"
    assert store.get_wait_condition("t-2") is None


def test_knowledge_records_are_kept_by_id(store: Store) -> None:
    """A knowledge record is found by ID and listed once."""
    record = KnowledgeRecord(
        id="k-1", scope="organization", problem="p", approach="a", task_id="t-1", responsible="r"
    )
    store.save_knowledge_record(record)
    store.save_knowledge_record(record)
    assert store.get_knowledge_record("k-1") is not None
    assert [r.id for r in store.all_knowledge_records()] == ["k-1"]


def _operation(key: str, kind: str = "open_pr", status: str = "pending") -> dict[str, object]:
    return {"operation_key": key, "actor": "w-1", "operation": kind, "payload": {"n": 1}, "status": status}


def test_the_journal_records_gets_and_lists_operations(store: Store) -> None:
    """A recorded operation is found again by key, replaced on retry, and listed by kind."""
    journal = StoreOperationJournal(store=store)
    assert journal.get("op-1") is None
    journal.record(_operation("op-1"))
    journal.record(_operation("op-1", status="done"))
    journal.record(_operation("op-2"))
    journal.record(_operation("op-3", kind="push_branch"))
    found = journal.get("op-1")
    assert found is not None
    assert found["status"] == "done"
    assert found["payload"] == {"n": 1}
    assert sorted(str(op["operation_key"]) for op in journal.recorded("open_pr")) == ["op-1", "op-2"]
    assert journal.recorded("merge") == []


def test_the_journal_refuses_an_operation_without_a_key(store: Store) -> None:
    """An operation with no stable key cannot be journalled on any store."""
    with pytest.raises(ValueError, match="operation_key"):
        store.save_operation({"operation": "open_pr"})
