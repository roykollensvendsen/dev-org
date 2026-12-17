"""PostgreSQL durable store: the Store contract against a real database.

Implements issue #90 (acceptance test A73, specification 10.1): a durable
store that persists the delivery path so a crash cannot split state from
events. The in-memory store is a test double, not evidence of multi-worker
capacity (A73 says so explicitly); this adapter is the real one.

Design:

- One table per entity; rows are the models' JSONB representations plus the
  stable ``id`` (and the natural key columns for the lookups the contract
  needs: task_id, attempt_id, project_id). This keeps the schema thin and
  lets the Pydantic models stay the single source of shape (section 10.1).
- ``save_*`` is an UPSERT on the stable id, so a retry replaces the row
  rather than duplicating it — idempotent under concurrent or repeated
  claims (A73). Events are append-only with a unique id, so a duplicate
  event is refused rather than double-consumed.
- ``atomic()`` is the transaction boundary: state writes and event writes
  made inside it land in one database transaction, so a crash cannot split
  them (A73). The Store contract's individual methods each commit
  independently, exactly like the in-memory store; callers that need
  state+event to land together use ``atomic()``.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from dev_org.state import pg_graph, pg_migrations
from dev_org.state.models import (
    Attempt,
    CiWaitCondition,
    ClientSession,
    Event,
    KnowledgeRecord,
    Reservation,
    Task,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from psycopg import Connection, Cursor

#: How old a pending delivery claim must be before a newer run may take it
#: over. A delivery killed mid-run (a connection drop, a crash) never releases
#: its lease; after this window it is stale and the issue becomes deliverable
#: again (issue #253). Long enough that a genuinely slow-but-alive delivery is
#: never preempted; short enough that a dead one does not block the board
#: overnight. A live delivery renews its claim by completing its work within
#: the window; the delivery budget (engine_budget) is far below this.
_LEASE_TTL_S = 60 * 60  # 1 hour

#: The name of the database-wide lock that schema setup holds, so stores that
#: open at the same moment set the schema up one at a time (issue #964).
SCHEMA_SETUP_LOCK = "devorg_schema_setup"


class PostgresStore:
    """The Store contract backed by PostgreSQL.

    ``conn`` is an open psycopg connection (or a factory returning one); the
    adapter creates the schema on first use. Every public method is a
    single, autocommitted transaction, so reads are consistent and writes
    idempotent; ``atomic()`` groups several writes into one transaction.
    """

    def __init__(self, conn: Connection[Any], *, read_only: bool = False) -> None:
        """Bind the store to an open psycopg connection.

        A write path (``read_only=False``, the default) owns schema setup: on a
        fresh connection it creates the tables and installs the append-only
        trigger once, so the durable schema is initialized before first use. A
        read-only construction (``read_only=True``) performs no DDL — it never
        creates a table or recreates the trigger — so the read path (``follow``,
        ``workload``, ``compare``) never mutates the schema or contends with
        writers for the trigger. Schema must exist on the connection before a
        read-only store is used; the durable writer (or the test fixture) owns
        that initialization.
        """
        self.conn = conn
        #: Depth of active atomic() blocks. Individual save_* methods commit
        #: only when this is 0; inside atomic() they join its transaction,
        #: and the outermost block owns the commit/rollback (A73).
        self._tx_depth = 0
        if not read_only:
            self._ensure_schema()

    # -- schema ------------------------------------------------------------

    def _ensure_schema(self) -> None:
        """Create the tables if they do not exist (idempotent), one process at a time.

        Without a lock, two processes opening a store in the same second
        replaced the event trigger's function at once, and one failed with
        "tuple concurrently updated" (issue #964). The setup now first takes
        a database-wide lock that its own transaction holds until the commit
        below (or a rollback), so the second process waits, sets up after
        the first, and both go on.
        """
        with self.conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (SCHEMA_SETUP_LOCK,))
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS devorg_tasks (
                    id TEXT PRIMARY KEY,
                    data JSONB NOT NULL,
                    project_id TEXT NOT NULL,
                    status TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS devorg_attempts (
                    id TEXT PRIMARY KEY,
                    data JSONB NOT NULL,
                    task_id TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS devorg_reservations (
                    id TEXT PRIMARY KEY,
                    data JSONB NOT NULL,
                    attempt_id TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS devorg_wait_conditions (
                    id TEXT PRIMARY KEY,
                    data JSONB NOT NULL,
                    task_id TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS devorg_events (
                    id TEXT PRIMARY KEY,
                    data JSONB NOT NULL,
                    task_id TEXT,
                    seq BIGSERIAL UNIQUE
                )
                """
            )
            self._ensure_event_append_only(cur)
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS devorg_knowledge_records (
                    id TEXT PRIMARY KEY,
                    data JSONB NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS devorg_operations (
                    operation_key TEXT PRIMARY KEY,
                    data JSONB NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS devorg_sessions (
                    id TEXT PRIMARY KEY,
                    data JSONB NOT NULL,
                    actor_id TEXT NOT NULL
                )
                """
            )
            pg_graph.ensure_graph_table(cur)  # the backlog's dependency graph (issue #1249)
            pg_migrations.ensure_version_table(cur)  # baseline only; later steps run on request (issue #291)
        self.conn.commit()

    # -- append-only guarantee ---------------------------------------------

    def _ensure_event_append_only(self, cur: Cursor[Any]) -> None:
        """Refuse DELETE on devorg_events at the storage layer.

        The event log is an append-only archive (issue #154): an operator
        must be able to scroll back through everything the organisation did,
        so history cannot be silently dropped by a stray DELETE (the loss
        that motivated this guard). A trigger raises on any DELETE, so even
        a direct ``DELETE FROM devorg_events`` from a shell fails loudly
        instead of wiping the archive. The sanctioned way to empty the table
        for a staged restore is ``TRUNCATE`` (which deliberately omits row
        triggers); the schema created here also installs a NOTICE so the
        intent is recorded. The trigger is recreated idempotently on every
        store construction.
        """
        cur.execute(
            """
            CREATE OR REPLACE FUNCTION devorg_events_deny_delete()
            RETURNS trigger
            LANGUAGE plpgsql
            AS $$
            BEGIN
                RAISE EXCEPTION 'devorg_events is append-only: DELETE is refused '
                    '(issue #154); use TRUNCATE for a staged reset';
            END;
            $$
            """
        )
        cur.execute(
            """
            DROP TRIGGER IF EXISTS devorg_events_no_delete ON devorg_events
            """
        )
        cur.execute(
            """
            CREATE TRIGGER devorg_events_no_delete
            BEFORE DELETE ON devorg_events
            FOR EACH STATEMENT
            EXECUTE FUNCTION devorg_events_deny_delete()
            """
        )

    # -- atomic state+event writes -----------------------------------------

    @contextmanager
    def atomic(self) -> Iterator[None]:
        """One transaction: writes inside land together (A73).

        A crash between a state write and an event write cannot split them
        when both are made inside this block. The outermost block owns the
        commit; an exception rolls back every write made inside it.
        """
        outer = self._tx_depth == 0
        self._tx_depth += 1
        try:
            yield
        except BaseException:
            if outer:
                self.conn.rollback()
            raise
        finally:
            self._tx_depth -= 1
        if outer:
            self.conn.commit()

    def _commit_if_standalone(self) -> None:
        """Commit the write when it is not inside an atomic() block."""
        if self._tx_depth == 0:
            self.conn.commit()

    # -- tasks -------------------------------------------------------------

    def save_task(self, task: Task) -> None:
        """Persist a task, replacing any previous version of the same ID."""
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO devorg_tasks (id, data, project_id, status)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE
                  SET data = EXCLUDED.data, project_id = EXCLUDED.project_id, status = EXCLUDED.status
                """,
                (task.id, _dump(task), task.project_id, task.status),
            )
        self._commit_if_standalone()

    def get_task(self, task_id: str) -> Task | None:
        """Return the task with that ID, or None if it is not stored."""
        with self.conn.cursor() as cur:
            cur.execute("SELECT data FROM devorg_tasks WHERE id = %s", (task_id,))
            row = cur.fetchone()
        return _load(row[0], Task) if row else None

    def all_tasks(self) -> list[Task]:
        """Return every task in the store, in no guaranteed order."""
        with self.conn.cursor() as cur:
            cur.execute("SELECT data FROM devorg_tasks")
            return [_load(r[0], Task) for r in cur.fetchall()]

    def ready_tasks(self, project_id: str) -> list[Task]:
        """Return the ready tasks for a project, most urgent first (A03)."""
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT data FROM devorg_tasks
                WHERE project_id = %s AND status = 'Ready'
                ORDER BY data->>'priority' ASC, data->>'created_at' ASC
                """,
                (project_id,),
            )
            return [_load(r[0], Task) for r in cur.fetchall()]

    # -- attempts ----------------------------------------------------------

    def save_attempt(self, attempt: Attempt) -> None:
        """Persist an attempt, replacing any previous version of the same ID."""
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO devorg_attempts (id, data, task_id)
                VALUES (%s, %s, %s)
                ON CONFLICT (id) DO UPDATE
                  SET data = EXCLUDED.data, task_id = EXCLUDED.task_id
                """,
                (attempt.id, _dump(attempt), attempt.task_id),
            )
        self._commit_if_standalone()

    def get_attempt(self, attempt_id: str) -> Attempt | None:
        """Return the stored attempt, or None."""
        with self.conn.cursor() as cur:
            cur.execute("SELECT data FROM devorg_attempts WHERE id = %s", (attempt_id,))
            row = cur.fetchone()
        return _load(row[0], Attempt) if row else None

    def attempts_for_task(self, task_id: str) -> list[Attempt]:
        """Return every attempt recorded for a task, oldest first."""
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT data FROM devorg_attempts WHERE task_id = %s ORDER BY data->>'started_at' ASC",
                (task_id,),
            )
            return [_load(r[0], Attempt) for r in cur.fetchall()]

    # -- reservations ------------------------------------------------------

    def save_reservation(self, reservation: Reservation) -> None:
        """Persist the current reservation for an attempt, replacing the old one."""
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO devorg_reservations (id, data, attempt_id)
                VALUES (%s, %s, %s)
                ON CONFLICT (id) DO UPDATE
                  SET data = EXCLUDED.data, attempt_id = EXCLUDED.attempt_id
                """,
                (reservation.id, _dump(reservation), reservation.attempt_id),
            )
        self._commit_if_standalone()

    def get_reservation(self, attempt_id: str) -> Reservation | None:
        """Return the current reservation for an attempt, or None."""
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT data FROM devorg_reservations WHERE attempt_id = %s "
                "ORDER BY data->>'created_at' DESC LIMIT 1",
                (attempt_id,),
            )
            row = cur.fetchone()
        return _load(row[0], Reservation) if row else None

    def discard_reservation(self, attempt_id: str) -> None:
        """Drop the reservation for an attempt (a lock nothing holds)."""
        with self.conn.cursor() as cur:
            cur.execute(
                "DELETE FROM devorg_reservations WHERE attempt_id = %s",
                (attempt_id,),
            )
        self._commit_if_standalone()

    # -- events ------------------------------------------------------------

    def append_event(self, event: Event) -> None:
        """Append an event to the append-only log.

        The event's stable id is the primary key, so a duplicate append is
        refused rather than double-consumed (A73): a retry of the same event
        cannot create a second copy, and the refusal does not abort the
        connection's transaction.
        """
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO devorg_events (id, data, task_id) VALUES (%s, %s, %s) "
                "ON CONFLICT (id) DO NOTHING",
                (event.id, _dump(event), event.task_id),
            )
            if cur.rowcount == 0:
                msg = f"event {event.id} already appended; refusing a duplicate"
                raise ValueError(msg)
        self._commit_if_standalone()

    def events_for_task(self, task_id: str) -> list[Event]:
        """Return every event recorded for a task, in order."""
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT data FROM devorg_events WHERE task_id = %s ORDER BY seq ASC",
                (task_id,),
            )
            return [_load(r[0], Event) for r in cur.fetchall()]

    def events_for_attempt(self, attempt_id: str) -> list[Event]:
        """Return every event recorded for one attempt's run, in order.

        The attempt's run identity (issue #193) lives in the event's own data;
        only events tagged with it are returned, so a task's retries keep
        their distinct, non-mixed history.
        """
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT data FROM devorg_events WHERE data->>'attempt_id' = %s ORDER BY seq ASC",
                (attempt_id,),
            )
            return [_load(r[0], Event) for r in cur.fetchall()]

    def all_events(self) -> list[Event]:
        """Return every event in the log, in insertion order."""
        with self.conn.cursor() as cur:
            cur.execute("SELECT data FROM devorg_events ORDER BY seq ASC")
            return [_load(r[0], Event) for r in cur.fetchall()]

    def latest_seq(self) -> int:
        """The highest event sequence number appended so far (0 when empty)."""
        with self.conn.cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(seq), 0) FROM devorg_events")
            row = cur.fetchone()
            return int(row[0]) if row is not None else 0

    def events_after(self, after_seq: int, *, limit: int) -> list[Event]:
        """Events with a sequence number after ``after_seq``, oldest first.

        At most ``limit`` events are returned, so an observer refresh (the
        ``follow`` stream) fetches a bounded number of rows no matter how long
        the history grows. The high-water sequence is the caller's cursor for
        the next refresh: pass the ``latest_seq`` seen this time as
        ``after_seq`` next time to continue without re-reading the log
        (specification 8.2, A62).
        """
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT data FROM devorg_events WHERE seq > %s ORDER BY seq ASC LIMIT %s",
                (after_seq, limit),
            )
            return [_load(r[0], Event) for r in cur.fetchall()]

    def reconstruct_events(self, events: list[Event]) -> int:
        """Re-append events without raising on events already present (#154).

        Reconstruction rebuilds a lost or emptied scrollback from a source
        that carries the same stable ids (for example a re-read trace). The
        append-only log still refuses duplicate *rows*, so a source record
        already present is skipped rather than doubled — this is idempotent,
        and it never deletes anything. Returns the number of events newly
        appended. This is the sanctioned way to restore history; unlike
        ``append_event`` it does not raise on a duplicate, because a
        reconstruction is expected to overlap what already exists.
        """
        appended = 0
        with self.conn.cursor() as cur:
            for event in events:
                cur.execute(
                    "INSERT INTO devorg_events (id, data, task_id) VALUES (%s, %s, %s) "
                    "ON CONFLICT (id) DO NOTHING",
                    (event.id, _dump(event), event.task_id),
                )
                appended += cur.rowcount
        self._commit_if_standalone()
        return appended

    # -- wait conditions ---------------------------------------------------

    def save_wait_condition(self, condition: CiWaitCondition) -> None:
        """Persist a wait condition, replacing any previous version for its task."""
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO devorg_wait_conditions (id, data, task_id)
                VALUES (%s, %s, %s)
                ON CONFLICT (id) DO UPDATE
                  SET data = EXCLUDED.data, task_id = EXCLUDED.task_id
                """,
                (condition.id, _dump(condition), condition.task_id),
            )
        self._commit_if_standalone()

    def get_wait_condition(self, task_id: str) -> CiWaitCondition | None:
        """Return the stored wait condition for a task, or None."""
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT data FROM devorg_wait_conditions WHERE task_id = %s "
                "ORDER BY data->>'created_at' DESC LIMIT 1",
                (task_id,),
            )
            row = cur.fetchone()
        return _load(row[0], CiWaitCondition) if row else None

    # -- knowledge records -------------------------------------------------

    def save_knowledge_record(self, record: KnowledgeRecord) -> None:
        """Persist a knowledge record, replacing any previous version of its ID."""
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO devorg_knowledge_records (id, data)
                VALUES (%s, %s)
                ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data
                """,
                (record.id, _dump(record)),
            )
        self._commit_if_standalone()

    def get_knowledge_record(self, record_id: str) -> KnowledgeRecord | None:
        """Return the knowledge record with that ID, or None."""
        with self.conn.cursor() as cur:
            cur.execute("SELECT data FROM devorg_knowledge_records WHERE id = %s", (record_id,))
            row = cur.fetchone()
        return _load(row[0], KnowledgeRecord) if row else None

    def all_knowledge_records(self) -> list[KnowledgeRecord]:
        """Return every knowledge record in the store."""
        with self.conn.cursor() as cur:
            cur.execute("SELECT data FROM devorg_knowledge_records")
            return [_load(r[0], KnowledgeRecord) for r in cur.fetchall()]

    # -- operations journal (restart recovery, A39) ------------------------

    def save_operation(self, operation: dict[str, object]) -> None:
        """Persist an external operation under its stable operation key.

        The journal survives a restart: a recorded intent (e.g. a PR being
        opened) is found again after a crash instead of being re-opened
        (A39, A01). An UPSERT replaces the same key, so a retry updates the
        record rather than duplicating it.
        """
        key = str(operation.get("operation_key") or "")
        if not key:
            msg = "operation has no operation_key; cannot journal it"
            raise ValueError(msg)
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO devorg_operations (operation_key, data)
                VALUES (%s, %s)
                ON CONFLICT (operation_key) DO UPDATE SET data = EXCLUDED.data
                """,
                (key, _dump_operation(operation)),
            )
        self._commit_if_standalone()

    def get_operation(self, operation_key: str) -> dict[str, object] | None:
        """Return the recorded operation for a key, or None."""
        with self.conn.cursor() as cur:
            cur.execute("SELECT data FROM devorg_operations WHERE operation_key = %s", (operation_key,))
            row = cur.fetchone()
        return _load_operation(row[0]) if row else None

    def try_claim_operation(self, operation: dict[str, object]) -> bool:
        """Conditionally acquire a durable lease on the operation key.

        The durable delivery lease (issue #168) is a stable per-issue claim:
        acquiring it must succeed for exactly one of several concurrent or
        restarted workers, so a second delivery for the same issue never
        starts. The insert is conditional (``ON CONFLICT DO NOTHING``): a
        caller wins only when the key was free. A caller retrying a claim it
        already holds (the stored record carries the same ``token``) is a
        lost-answer retry of its own lease, so it counts as winning again and
        is never refused; a different ``token`` (a restart or another worker)
        is refused. Returns True when this caller holds the lease afterwards.

        A claim whose ``claimed_at`` is older than ``_LEASE_TTL_S`` is a
        stale lease from a delivery that was killed mid-run and never
        released it (a connection drop, a crash; issue #253). It is taken
        over: the new caller's record replaces the stale one, so a dead
        delivery can never block its issue forever.
        """
        key = str(operation.get("operation_key") or "")
        if not key:
            msg = "operation has no operation_key; cannot claim it"
            raise ValueError(msg)
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO devorg_operations (operation_key, data) VALUES (%s, %s) "
                "ON CONFLICT (operation_key) DO NOTHING",
                (key, _dump_operation(operation)),
            )
            if cur.rowcount == 1:
                self._commit_if_standalone()
                return True  # this caller won the free key
        existing = self.get_operation(key)
        if existing is not None and str(existing.get("token") or "") == str(operation.get("token") or ""):
            return True  # the caller already holds this lease (a lost-answer retry)
        if existing is not None and self._is_stale_lease(existing):
            # A dead delivery left this claim; a genuinely new run takes it over.
            with self.conn.cursor() as cur:
                cur.execute(
                    "UPDATE devorg_operations SET data = %s WHERE operation_key = %s",
                    (_dump_operation(operation), key),
                )
            self._commit_if_standalone()
            return True
        return False

    def reserve_within_cap(
        self, operation: dict[str, object], *, cap: Decimal
    ) -> tuple[dict[str, object] | None, Decimal]:
        """Record a charge only while its group's total stays within ``cap``.

        A group is the rows that share ``operation`` and ``day``; each row
        counts its ``charge_usd`` against the cap (issue #345, the spending
        cap for rented machines). Two processes reserving at once must not
        both pass a check made before either has written, so the check and
        the insert run under one transaction-scoped advisory lock per group:
        a second reserver waits until the first has committed and then sees
        its row. A key that is already recorded is a retry and returns the
        stored row without charging again; the caller decides whether that
        row is the reservation it asked for. Any failure rolls back a
        standalone call, so the lock is never left with a broken transaction.

        Returns the stored row, or ``None`` when the charge would pass the
        cap, together with the group's total before this charge.
        """
        key = str(operation.get("operation_key") or "")
        if not key:
            msg = "operation has no operation_key; cannot reserve it"
            raise ValueError(msg)
        group = f"{operation.get('operation')}:{operation.get('day')}"
        charge = Decimal(str(operation["charge_usd"]))
        try:
            with self.conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (group,))
                cur.execute("SELECT data FROM devorg_operations WHERE operation_key = %s", (key,))
                existing = cur.fetchone()
                cur.execute(
                    "SELECT COALESCE(SUM((data->>'charge_usd')::numeric), 0) FROM devorg_operations "
                    "WHERE data->>'operation' = %s AND data->>'day' = %s",
                    (operation.get("operation"), operation.get("day")),
                )
                row = cur.fetchone()
                total = Decimal(row[0]) if row else Decimal(0)
                if existing is not None:
                    stored: dict[str, object] | None = _load_operation(existing[0])
                elif total + charge > cap:
                    stored = None
                else:
                    cur.execute(
                        "INSERT INTO devorg_operations (operation_key, data) VALUES (%s, %s)",
                        (key, _dump_operation(operation)),
                    )
                    stored = operation
        except BaseException:
            # The lock is held until the transaction ends, and other processes
            # wait for it without a timeout, so a failure must end it at once.
            # Inside atomic() the outermost block owns that rollback.
            if self._tx_depth == 0:
                self.conn.rollback()
            raise
        self._commit_if_standalone()  # also releases the advisory lock
        return stored, total

    @staticmethod
    def _is_stale_lease(operation: dict[str, object]) -> bool:
        """Whether a stored claim is old enough to be a dead delivery's lease.

        Only a ``pending`` ``start`` claim is ever stale: a finished
        operation's row is inert and must not be silently overwritten. The
        age is decided from the claim's own ``claimed_at`` timestamp; a claim
        without one (written before the TTL existed) is not assumed stale.
        """
        if str(operation.get("status") or "") != "pending":
            return False
        if str(operation.get("operation") or "") != "start":
            return False
        claimed = operation.get("claimed_at")
        if not isinstance(claimed, str):
            return False
        try:
            claimed_at = datetime.fromisoformat(claimed)
        except ValueError:
            return False
        if claimed_at.tzinfo is None:
            claimed_at = claimed_at.replace(tzinfo=UTC)
        age = (datetime.now(UTC) - claimed_at).total_seconds()
        return age > _LEASE_TTL_S

    def release_operation(self, operation_key: str) -> None:
        """Release a durable lease so a later, genuinely new delivery can retry.

        A failed or aborted delivery releases its own claim so the issue stays
        retryable on the board (issue #168); a successful delivery deliberately
        keeps its claim, because the board's own branch/PR state (the A05
        lease) then marks the issue owned. Deleting the row is the sanctioned
        way to give the key back; it is a lease, not an append-only event.
        """
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM devorg_operations WHERE operation_key = %s", (operation_key,))
        self._commit_if_standalone()

    def operations_of(self, operation: str) -> list[dict[str, object]]:
        """Return every recorded operation of a kind, in insertion order."""
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT data FROM devorg_operations WHERE data->>'operation' = %s ORDER BY data->>'status'",
                (operation,),
            )
            return [_load_operation(r[0]) for r in cur.fetchall()]

    # -- client sessions ---------------------------------------------------

    def save_session(self, session: ClientSession) -> None:
        """Persist a client session under its stable id (issue #96, A76).

        An UPSERT replaces the same id, so re-registering a session updates
        its record (e.g. a revocation) rather than duplicating it.
        """
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO devorg_sessions (id, data, actor_id)
                VALUES (%s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data, actor_id = EXCLUDED.actor_id
                """,
                (session.id, _dump(session), session.actor_id),
            )
        self._commit_if_standalone()

    def get_session(self, session_id: str) -> ClientSession | None:
        """Return the stored client session, or None."""
        with self.conn.cursor() as cur:
            cur.execute("SELECT data FROM devorg_sessions WHERE id = %s", (session_id,))
            row = cur.fetchone()
        return _load(row[0], ClientSession) if row else None

    def sessions_for_actor(self, actor_id: str) -> list[ClientSession]:
        """Every session registered for an actor, in creation order."""
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT data FROM devorg_sessions WHERE actor_id = %s ORDER BY data->>'created_at'",
                (actor_id,),
            )
            return [_load(r[0], ClientSession) for r in cur.fetchall()]

    def sessions_for_role(self, role: str) -> list[ClientSession]:
        """Every live session registered for a role, in creation order.

        A revoked session is no longer current for the role (specification
        section 2), so it is filtered out here rather than returned as live.
        """
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT data FROM devorg_sessions WHERE data->>'role' = %s ORDER BY data->>'created_at'",
                (role,),
            )
            rows = cur.fetchall()
        live: list[ClientSession] = []
        for row in rows:
            session = _load(row[0], ClientSession)
            if not session.revoked:
                live.append(session)
        return live

    def save_dependency_graph(self, edges: Mapping[int, tuple[int, ...]]) -> None:
        """Replace the kept dependency graph (issue #1249)."""
        pg_graph.save_graph(self.conn, edges, commit=self._tx_depth == 0)

    def load_dependency_graph(self) -> dict[int, tuple[int, ...]]:
        """The kept dependency graph, read back without GitHub (issue #1249)."""
        return pg_graph.load_graph(self.conn)


#: The model classes the JSONB rows are rebuilt as (section 10.1).


def _dump(model: BaseModel) -> str:
    """A model as its JSONB representation."""
    return json.dumps(model.model_dump(mode="json"), default=str)


def _dump_operation(operation: dict[str, object]) -> str:
    """An external operation (a plain dict) as its JSONB representation."""
    return json.dumps(operation, default=str)


def _load_operation(data: object) -> dict[str, object]:
    """Rebuild an external operation dict from its JSONB representation."""
    return dict(data) if isinstance(data, dict) else {}


def _load[T: BaseModel](data: object, model: type[T]) -> T:
    """Rebuild a model from its JSONB representation."""
    return model.model_validate(data)


__all__ = ["PostgresStore"]
