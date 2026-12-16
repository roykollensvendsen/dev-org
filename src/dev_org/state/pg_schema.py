"""The PostgreSQL store's schema: a recorded version and numbered migrations.

Before issue #291 the tables were created with ``CREATE TABLE IF NOT
EXISTS`` every time a store opened, so a changed column never reached an
existing database and nobody could tell which version of the tables a hub
ran. Now the database keeps a ``devorg_schema_version`` table, and every
change to the tables is a numbered migration applied in order.

Two entry points, with different reach:

- ``ensure_baseline`` brings a database up to migration 1, the tables as
  they stood when versioning began. A write-path store calls it on opening,
  as it always created its tables; it is idempotent and never goes past 1.
- ``migrate`` applies the later migrations, in order, only when asked to.
  Opening a store never applies migration 2 or above.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence

    from psycopg import Connection, Cursor

#: The name of the database-wide lock that schema setup holds, so stores that
#: open at the same moment set the schema up one at a time (issue #964).
SCHEMA_SETUP_LOCK = "devorg_schema_setup"

#: The table that records which migrations a database has had.
VERSION_TABLE = "devorg_schema_version"


@dataclass(frozen=True)
class Migration:
    """One numbered change to the tables: its number, a label, and its SQL."""

    version: int
    description: str
    statements: tuple[str, ...]


_EVENT_TRIGGER = (
    # The event log is append-only (issue #154): a DELETE is refused at the
    # storage layer; TRUNCATE (no row triggers) stays the sanctioned reset.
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
    """,
    "DROP TRIGGER IF EXISTS devorg_events_no_delete ON devorg_events",
    """
    CREATE TRIGGER devorg_events_no_delete
    BEFORE DELETE ON devorg_events
    FOR EACH STATEMENT
    EXECUTE FUNCTION devorg_events_deny_delete()
    """,
)

#: Migration 1: the tables as they stood when versioning began (issue #291).
BASELINE = Migration(
    version=1,
    description="baseline: tasks, attempts, reservations, events, journal, sessions",
    statements=(
        """CREATE TABLE IF NOT EXISTS devorg_tasks (
            id TEXT PRIMARY KEY, data JSONB NOT NULL, project_id TEXT NOT NULL, status TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS devorg_attempts (
            id TEXT PRIMARY KEY, data JSONB NOT NULL, task_id TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS devorg_reservations (
            id TEXT PRIMARY KEY, data JSONB NOT NULL, attempt_id TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS devorg_wait_conditions (
            id TEXT PRIMARY KEY, data JSONB NOT NULL, task_id TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS devorg_events (
            id TEXT PRIMARY KEY, data JSONB NOT NULL, task_id TEXT, seq BIGSERIAL UNIQUE)""",
        *_EVENT_TRIGGER,
        """CREATE TABLE IF NOT EXISTS devorg_knowledge_records (
            id TEXT PRIMARY KEY, data JSONB NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS devorg_operations (
            operation_key TEXT PRIMARY KEY, data JSONB NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS devorg_sessions (
            id TEXT PRIMARY KEY, data JSONB NOT NULL, actor_id TEXT NOT NULL)""",
    ),
)

#: Every migration, in order. A new change to the tables is appended here
#: with the next number; an applied migration is never edited.
MIGRATIONS: tuple[Migration, ...] = (BASELINE,)


def _lock_and_version_table(cur: Cursor[Any]) -> None:
    """Take the setup lock and make sure the version table exists."""
    cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (SCHEMA_SETUP_LOCK,))
    cur.execute(
        "CREATE TABLE IF NOT EXISTS devorg_schema_version ("
        " version INTEGER PRIMARY KEY, description TEXT NOT NULL,"
        " applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
    )


def _current(cur: Cursor[Any]) -> int:
    cur.execute("SELECT coalesce(max(version), 0) FROM devorg_schema_version")
    row = cur.fetchone()
    return int(row[0]) if row else 0


def _apply(cur: Cursor[Any], migration: Migration) -> None:
    for statement in migration.statements:
        cur.execute(statement)
    cur.execute(
        "INSERT INTO devorg_schema_version (version, description) VALUES (%s, %s)"
        " ON CONFLICT (version) DO NOTHING",
        (migration.version, migration.description),
    )


def schema_version(conn: Connection[Any]) -> int:
    """The highest migration this database has had (0 when it has none)."""
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass(%s)", (VERSION_TABLE,))
        row = cur.fetchone()
        version = _current(cur) if row and row[0] is not None else 0
    conn.commit()
    return version


def ensure_baseline(conn: Connection[Any]) -> None:
    """Bring the database to migration 1, idempotently, one process at a time.

    The baseline statements run every time, as the old start-up did, so a
    database whose tables were dropped for a restore gets them back. Nothing
    past migration 1 is ever applied here.
    """
    with conn.cursor() as cur:
        _lock_and_version_table(cur)
        _apply(cur, BASELINE)
    conn.commit()


def migrate(
    conn: Connection[Any],
    *,
    target: int | None = None,
    migrations: Sequence[Migration] = MIGRATIONS,
) -> int:
    """Apply the migrations after the current version, in order, up to ``target``.

    Each migration and its version row land in one transaction with the
    setup lock held, so two hubs never apply the same step twice. Returns
    the version the database stands at afterwards.
    """
    ordered = sorted(migrations, key=lambda m: m.version)
    if [m.version for m in ordered] != list(range(1, len(ordered) + 1)):
        msg = "migrations must be numbered 1, 2, 3, ... without gaps"
        raise ValueError(msg)
    goal = ordered[-1].version if target is None else target
    with conn.cursor() as cur:
        _lock_and_version_table(cur)
        current = _current(cur)
        for migration in ordered:
            if current < migration.version <= goal:
                _apply(cur, migration)
                current = migration.version
    conn.commit()
    return current


__all__ = [
    "BASELINE",
    "MIGRATIONS",
    "SCHEMA_SETUP_LOCK",
    "VERSION_TABLE",
    "Migration",
    "ensure_baseline",
    "migrate",
    "schema_version",
]
