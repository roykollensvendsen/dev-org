"""Numbered schema migrations for the PostgreSQL store (issue #291).

The store creates its baseline tables at start-up, which is version 1 of the
schema. Every later change to the tables is a numbered migration here, and
runs only when an operator or a test calls :func:`migrate`: opening a store
never applies one silently. The ``devorg_schema_version`` table records which
version a hub runs, so anybody can tell (LOG-R2, LOG-R22).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from dev_org.foundation.state.pg import pg_backlog

if TYPE_CHECKING:
    from collections.abc import Sequence

    from psycopg import Connection, Cursor

#: The version the start-up tables of ``PostgresStore`` amount to.
BASELINE_VERSION = 1


@dataclass(frozen=True)
class Migration:
    """One step from ``version - 1`` to ``version``."""

    version: int
    description: str
    sql: str


#: Migration 4 (issue #4557): each task row gains an empty text, and a task
#: with an old board number gets it as its GitHub number. Rows keep the rest.
TASK_TRACKERS_SQL = """
UPDATE devorg_tasks SET data = data || jsonb_build_object('body', '') WHERE NOT data ? 'body';
UPDATE devorg_tasks
SET data = data || jsonb_build_object(
    'trackers', jsonb_build_object('github', jsonb_build_object('number', data->>'external_id', 'url', NULL))
)
WHERE NOT data ? 'trackers' AND COALESCE(data->>'external_id', '') <> '';
UPDATE devorg_tasks SET data = data || jsonb_build_object('trackers', '{}'::jsonb)
WHERE NOT data ? 'trackers';
"""

#: Migration 5 (issue #6750): the events of one attempt are found by an index.
#: Without it each lookup read the whole events table, over 1 GB on the hub,
#: and ``dev-org status`` made several per running delivery. The writer's
#: start-up makes it too, as with migration 3.
EVENTS_BY_ATTEMPT_SQL = (
    "CREATE INDEX IF NOT EXISTS devorg_events_attempt ON devorg_events ((data->>'attempt_id'), seq)"
)

#: Every migration after the baseline, in the order they apply.
MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=2,
        description="index the operations journal by kind of operation",
        sql=("CREATE INDEX IF NOT EXISTS devorg_operations_kind ON devorg_operations ((data->>'operation'))"),
    ),
    Migration(
        version=3,
        description="keep whole backlog tasks and every change to them",
        sql=pg_backlog.SCHEMA_SQL,
    ),
    Migration(
        version=4,
        description="give each stored task its text and its GitHub number as a tracker",
        sql=TASK_TRACKERS_SQL,
    ),
    Migration(
        version=5,
        description="index the event log by the attempt each event belongs to",
        sql=EVENTS_BY_ATTEMPT_SQL,
    ),
)


def ensure_version_table(cur: Cursor[Any]) -> None:
    """Create the version table, and record the baseline when it is empty."""
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS devorg_schema_version (
            version INTEGER PRIMARY KEY,
            description TEXT NOT NULL,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    cur.execute(
        """
        INSERT INTO devorg_schema_version (version, description)
        SELECT %s, 'baseline tables created at start-up'
        WHERE NOT EXISTS (SELECT 1 FROM devorg_schema_version)
        """,
        (BASELINE_VERSION,),
    )


def current_version(conn: Connection[Any]) -> int:
    """The highest schema version applied to this database (0 when none)."""
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('devorg_schema_version')")
        row = cur.fetchone()
        if row is None or row[0] is None:
            return 0
        cur.execute("SELECT COALESCE(MAX(version), 0) FROM devorg_schema_version")
        found = cur.fetchone()
    return int(found[0]) if found else 0


def migrate(
    conn: Connection[Any],
    *,
    target: int | None = None,
    migrations: Sequence[Migration] = MIGRATIONS,
) -> list[int]:
    """Apply the pending migrations up to ``target`` in order; return their numbers.

    Each migration and its version row commit together, so a failed step
    leaves the database at the version before it.
    """
    ordered = sorted(migrations, key=lambda m: m.version)
    applied: list[int] = []
    for migration in ordered:
        if target is not None and migration.version > target:
            break
        if migration.version <= current_version(conn):
            continue
        with conn.cursor() as cur:
            cur.execute(migration.sql)
            cur.execute(
                "INSERT INTO devorg_schema_version (version, description) VALUES (%s, %s)",
                (migration.version, migration.description),
            )
        conn.commit()
        applied.append(migration.version)
    return applied


__all__ = [
    "BASELINE_VERSION",
    "MIGRATIONS",
    "Migration",
    "current_version",
    "ensure_version_table",
    "migrate",
]
