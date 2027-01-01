"""PostgresStore: the Store contract against a real PostgreSQL (A73).

The in-memory store is a test double and is explicitly not evidence of
multi-worker capacity (A73). These tests exercise the real PostgreSQL
adapter: the full Store contract, idempotent concurrent-style mutations,
and — the heart of #90 — that a state write and an event write made inside
``atomic()`` land in one transaction, so a crash cannot split them.

The tests need a reachable PostgreSQL (a local container in the dev
workflow). They are skipped when none is configured, so CI without a
database still passes — the deterministic store covers contract shape
there, and this file is the real-database evidence.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import _pg
import psycopg
import pytest

from dev_org.foundation.state import PostgresStore
from dev_org.foundation.state.models import (
    Attempt,
    CiWaitCondition,
    Event,
    KnowledgeRecord,
    Reservation,
    Task,
)
from dev_org.foundation.state.pg import pg_migrations


@pytest.fixture
def store(pg_test_dsn: str | None) -> PostgresStore:
    """A PostgresStore on a fresh connection; schema exists, tables empty.

    Runs on the run's disposable database (never the operational ``devorg``,
    t-GH-166). Skipped when no PostgreSQL is reachable (e.g. CI), so the
    suite passes without a database; the deterministic store covers contract
    shape there, and this file is the real-database evidence (A73).
    """
    if pg_test_dsn is None:
        pytest.skip("PostgreSQL is not reachable; skipping the real-store evidence")
    try:
        conn = psycopg.connect(pg_test_dsn)
    except Exception:  # noqa: BLE001 - any failure to reach PostgreSQL skips
        pytest.skip("PostgreSQL is not reachable; skipping the real-store evidence")
    try:
        store = PostgresStore(conn)
        _pg.wipe_connection(conn, expected=_pg.dbname_of(pg_test_dsn))
        yield store
    finally:
        conn.close()


def _task(task_id: str = "t-1", *, priority: str = "P2", status: str = "Ready") -> Task:
    """A task with the fields the contract reads."""
    return Task(
        id=task_id,
        organization_id="o-1",
        project_id="p-1",
        external_id="GH-1",
        title=f"task {task_id}",
        priority=priority,  # type: ignore[arg-type]
        status=status,
    )


def _event(task_id: str | None = "t-1", *, key: str = "e1") -> Event:
    """A minimal event for the append-only log."""
    return Event(
        id=f"ev-{key}",
        event_type="task.progress",
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        attempt_id="a-t-1",
        source="test",
        payload={"files_changed": 1},
    )


# -- the Store contract against a real database ---------------------------


def test_save_and_get_task_round_trip(store: PostgresStore) -> None:
    """A task saved is the same task read back (the contract's core)."""
    store.save_task(_task())
    loaded = store.get_task("t-1")
    assert loaded is not None
    assert loaded.title == "task t-1"
    assert loaded.priority == "P2"
    assert loaded.external_id == "GH-1"


def test_save_replaces_a_previous_version(store: PostgresStore) -> None:
    """An UPSERT replaces, so a retry never duplicates the task (A73)."""
    first = _task()
    first.title = "first version"
    store.save_task(first)
    store.save_task(_task())
    assert len(store.all_tasks()) == 1
    assert store.get_task("t-1").title == "task t-1"  # type: ignore[union-attr]


def test_ready_tasks_are_prioritized(store: PostgresStore) -> None:
    """P0 before P1 before P2, and never a non-Ready task (A03)."""
    store.save_task(_task("t-low", priority="P2"))
    store.save_task(_task("t-high", priority="P0"))
    store.save_task(_task("t-mid", priority="P1"))
    store.save_task(_task("t-waiting", priority="P0", status="In progress"))
    ready = store.ready_tasks("p-1")
    assert [t.id for t in ready] == ["t-high", "t-mid", "t-low"]


def test_attempts_round_trip_in_order(store: PostgresStore) -> None:
    """Attempts persist and come back oldest first for a task."""
    store.save_attempt(Attempt(id="a-2", task_id="t-1"))
    store.save_attempt(Attempt(id="a-1", task_id="t-1"))
    loaded = store.attempts_for_task("t-1")
    assert [a.id for a in loaded] == ["a-2", "a-1"]  # saved order, not id order


def test_reservation_is_replaced_not_duplicated(store: PostgresStore) -> None:
    """The current reservation for an attempt is the latest one (A73)."""
    lease = datetime.now(UTC) + timedelta(minutes=5)
    store.save_reservation(
        Reservation(
            id="r-1",
            attempt_id="a-1",
            worker_id="w",
            ownership_number=1,
            fencing_token="tok-1",  # noqa: S106 - a fencing token, not a password
            lease_expires_at=lease,
        )
    )
    store.save_reservation(
        Reservation(
            id="r-2",
            attempt_id="a-1",
            worker_id="w",
            ownership_number=2,
            fencing_token="tok-2",  # noqa: S106 - a fencing token, not a password
            lease_expires_at=lease,
        )
    )
    loaded = store.get_reservation("a-1")
    assert loaded is not None
    assert loaded.ownership_number == 2  # the newer reservation won


def test_wait_condition_round_trip(store: PostgresStore) -> None:
    """A CI wait condition persists and is found by task."""
    store.save_wait_condition(
        CiWaitCondition(id="c-1", task_id="t-1", repo="r", sha="abc", check_name="checks", next_action="wait")
    )
    loaded = store.get_wait_condition("t-1")
    assert loaded is not None
    assert loaded.sha == "abc"


def test_events_append_in_order_and_never_duplicate(store: PostgresStore) -> None:
    """Events are append-only and ordered; a duplicate id is refused (A73)."""
    store.append_event(_event(key="e1"))
    store.append_event(_event(key="e2"))
    assert [e.id for e in store.events_for_task("t-1")] == ["ev-e1", "ev-e2"]

    # A retry of the same event id must not create a second copy.
    with pytest.raises(ValueError, match="already appended"):
        store.append_event(_event(key="e1"))
    # The refusal holds no lock that would keep another process from opening its store.
    assert store.conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


def test_events_cannot_be_deleted(store: PostgresStore) -> None:
    """A raw DELETE on the event log is refused by the storage layer (#154).

    The event log is an append-only archive an operator scrolls back through;
    a stray DELETE (the exact loss that motivated the guard) must fail loudly
    rather than silently wipe history. TRUNCATE is the only sanctioned reset
    (it omits row triggers) and is used by the backup/test staging path.
    """
    store.append_event(_event(key="e1"))
    assert len(store.events_for_task("t-1")) == 1

    with store.conn.cursor() as cur:
        with pytest.raises(Exception, match="append-only"):
            cur.execute("DELETE FROM devorg_events")
        store.conn.rollback()

    # The event survives; neither the refused DELETE nor the rollback lost it.
    assert len(store.events_for_task("t-1")) == 1
    assert store.events_for_task("t-1")[0].id == "ev-e1"


def test_knowledge_records_round_trip(store: PostgresStore) -> None:
    """Knowledge records persist and are listed (A56's storage)."""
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
    loaded = store.get_knowledge_record("k-1")
    assert loaded is not None
    assert loaded.problem == "slow tests"
    assert [r.id for r in store.all_knowledge_records()] == ["k-1"]


def test_reconstruction_is_idempotent(store: PostgresStore) -> None:
    """Re-appending the same events never duplicates them and never deletes.

    The event log is an append-only archive (issue #154): an operator's
    scrollback is restored by re-reading its source. Events carry a stable id
    derived from their own identity, so re-constructing the same records
    appends each event once and skips what is already present — running the
    reconstruction twice leaves the exact same log, and nothing that was
    there is lost.
    """
    first = _event(key="e1")
    second = _event(key="e2")

    # First reconstruction appends both.
    assert store.reconstruct_events([first, second]) == 2
    assert [e.id for e in store.events_for_task("t-1")] == ["ev-e1", "ev-e2"]

    # A second reconstruction of the same events appends nothing new.
    assert store.reconstruct_events([first, second]) == 0
    assert [e.id for e in store.events_for_task("t-1")] == ["ev-e1", "ev-e2"]

    # A reconstruction that overlaps plus introduces a new event only adds it.
    third = _event(key="e3")
    assert store.reconstruct_events([second, third]) == 1
    assert [e.id for e in store.events_for_task("t-1")] == ["ev-e1", "ev-e2", "ev-e3"]


# -- the heart of #90: atomic state+event writes --------------------------


def test_state_and_event_land_in_one_transaction(store: PostgresStore) -> None:
    """A state write and an event write inside atomic() are one commit.

    A crash between the two cannot split them: either both are visible or
    neither is. This is acceptance test A73's "the two land atomically".
    """
    with store.atomic():
        store.save_task(_task())
        store.append_event(_event())

    assert store.get_task("t-1") is not None
    assert len(store.events_for_task("t-1")) == 1


def test_a_failed_atomic_block_rolls_back_both_writes(store: PostgresStore) -> None:
    """If anything inside atomic() fails, neither the state nor the event lands.

    The other half of atomicity: a crash mid-block must not leave a task
    without its event, or an event without its task.
    """

    def crash_mid_write() -> None:
        message = "crash mid-write"
        with store.atomic():
            store.save_task(_task())
            store.append_event(_event())
            raise RuntimeError(message)

    with pytest.raises(RuntimeError):
        crash_mid_write()

    assert store.get_task("t-1") is None
    assert store.events_for_task("t-1") == []


def _claim(key: str, token: str, claimed_at: str) -> dict[str, object]:
    """A delivery claim for one issue, the shape `_delivery_lease` writes."""
    return {
        "operation_key": key,
        "actor": "worker-1",
        "operation": "start",
        "payload": {"task_id": key, "branch": f"devorg-{key}-fix"},
        "status": "pending",
        "external_ref": None,
        "token": token,
        "claimed_at": claimed_at,
    }


def test_a_fresh_claim_by_another_worker_is_refused(store: PostgresStore) -> None:
    """A live delivery's lease is not taken over: one run per issue (issue #168)."""
    now = datetime.now(UTC).isoformat()
    assert store.try_claim_operation(_claim("t-1", "run-a", now)) is True
    assert store.try_claim_operation(_claim("t-1", "run-b", now)) is False


def test_a_stale_claim_is_taken_over_after_the_lease_ttl(store: PostgresStore) -> None:
    """A killed delivery's old lease cannot block the issue forever (issue #253).

    A delivery that is killed mid-run (a connection drop, a crash) never
    releases its claim. Once the claim is older than the lease TTL, a later,
    genuinely new run may take it over — otherwise one dead run would block
    the issue permanently and the loop would look idle while stuck.
    """
    stale = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    assert store.try_claim_operation(_claim("t-1", "dead-run", stale)) is True
    # A second worker arrives long after the first died: it wins the stale lease.
    assert store.try_claim_operation(_claim("t-1", "fresh-run", datetime.now(UTC).isoformat())) is True


def test_a_recent_claim_by_another_worker_is_not_taken_over(store: PostgresStore) -> None:
    """A claim younger than the TTL is a live delivery; a new run must wait."""
    recent = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    assert store.try_claim_operation(_claim("t-1", "run-a", recent)) is True
    assert store.try_claim_operation(_claim("t-1", "run-b", datetime.now(UTC).isoformat())) is False


# -- the versioned schema (issue #291) ------------------------------------


def _reset_to_baseline(store: PostgresStore) -> None:
    """Put the database back at version 1, as a hub opened before any migration."""
    with store.conn.cursor() as cur:
        cur.execute("DROP INDEX IF EXISTS devorg_operations_kind")
        cur.execute("DELETE FROM devorg_schema_version WHERE version > %s", (pg_migrations.BASELINE_VERSION,))
        pg_migrations.ensure_version_table(cur)  # the wipe between tests empties the version table too
    store.conn.commit()
    assert pg_migrations.current_version(store.conn) == pg_migrations.BASELINE_VERSION


def test_opening_a_store_records_the_baseline_and_applies_no_migration(store: PostgresStore) -> None:
    """Start-up creates the version table at the baseline; later steps wait to be asked."""
    _reset_to_baseline(store)
    PostgresStore(store.conn)  # a second start-up on the same database
    assert pg_migrations.current_version(store.conn) == pg_migrations.BASELINE_VERSION


def test_migrate_brings_version_n_to_n_plus_one(store: PostgresStore) -> None:
    """Asked to migrate, a database at version 1 gets migration 2 and records it."""
    _reset_to_baseline(store)
    assert pg_migrations.migrate(store.conn, target=2) == [2]
    assert pg_migrations.current_version(store.conn) == 2
    with store.conn.cursor() as cur:
        cur.execute("SELECT to_regclass('devorg_operations_kind')")
        row = cur.fetchone()
    assert row is not None
    assert row[0] is not None
    assert pg_migrations.migrate(store.conn, target=2) == []  # nothing left to apply up to 2


def test_migration_4_brings_old_tasks_up_without_losing_one(store: PostgresStore) -> None:
    """An old task row, without text or trackers, survives migration 4 with its GitHub number."""
    _reset_to_baseline(store)
    pg_migrations.migrate(store.conn, target=3)
    old = {"id": "t-old", "organization_id": "o", "project_id": "p", "external_id": "GH-7", "title": "x"}
    with store.conn.cursor() as cur:
        cur.execute(
            "INSERT INTO devorg_tasks (id, data, project_id, status) VALUES (%s, %s::jsonb, %s, %s)",
            ("t-old", json.dumps(old), "p", "Ready"),
        )
    store.conn.commit()
    assert pg_migrations.current_version(store.conn) == 3  # opening alone moved nothing
    assert pg_migrations.migrate(store.conn, target=4) == [4]
    with store.conn.cursor() as cur:
        cur.execute("SELECT data FROM devorg_tasks WHERE id = 't-old'")
        row = cur.fetchone()
    assert row is not None
    assert row[0]["trackers"] == {"github": {"number": "GH-7", "url": None}}
    assert row[0]["body"] == ""
    loaded = store.get_task("t-old")
    assert loaded is not None
    assert loaded.trackers["github"].number == "GH-7"


# -- where the store's files live (issue #3880) ---------------------------

PG_PARTS = ("pg_store", "pg_graph", "pg_migrations", "pg_operations", "pg_sessions")


def test_the_postgresql_files_live_in_their_own_folder_with_no_old_address() -> None:
    state = Path(__file__).resolve().parents[5] / "src" / "dev_org" / "foundation" / "state"
    assert [part for part in PG_PARTS if not (state / "pg" / f"{part}.py").is_file()] == []
    assert [part for part in PG_PARTS if (state / f"{part}.py").exists()] == []
    assert [
        part for part in PG_PARTS if importlib.util.find_spec(f"dev_org.foundation.state.{part}") is not None
    ] == []
    assert importlib.import_module("dev_org.foundation.state.pg.pg_store").PostgresStore is PostgresStore


#: An import that still reads one of the store's files from ``state`` itself, not from ``state.pg``.
_PARTS = "|".join(PG_PARTS)
OLD_IMPORT = re.compile(
    rf"dev_org\.foundation\.state\.({_PARTS})\b"
    rf"|from dev_org\.foundation\.state import (\([^)]*|[^\n]*)\b({_PARTS})\b"
    rf"|from \.({_PARTS}) import"
)


def _old_imports(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    return [f"{path}: {hit.group(0).splitlines()[0]}" for hit in OLD_IMPORT.finditer(text)]


def test_no_file_in_src_or_tests_reads_the_store_from_its_old_address() -> None:
    root = Path(__file__).resolve().parents[5]
    files = sorted((root / "src").rglob("*.py")) + sorted((root / "tests").rglob("*.py"))
    files.remove(Path(__file__).resolve())  # this file's own examples of the old forms
    found = [line for path in files for line in _old_imports(path)]
    assert found == [], f"imports still at the old address: {found}"


def test_the_old_address_pattern_catches_each_old_form() -> None:
    old = (
        "from dev_org.foundation.state.pg_store import PostgresStore",
        "from dev_org.foundation.state import PostgresStore, pg_migrations",
        "from dev_org.foundation.state import (\n    pg_graph,\n)",
        "from .pg_sessions import save_session",
    )
    assert [text for text in old if not OLD_IMPORT.search(text)] == []
    assert OLD_IMPORT.search("from dev_org.foundation.state.pg import pg_migrations") is None
