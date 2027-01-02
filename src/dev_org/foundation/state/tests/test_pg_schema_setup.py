"""The order the PostgreSQL store sets up its tables in (issue #2711).

A stand-in connection records what the store runs, so no database is needed.
"""

from __future__ import annotations

import inspect
from typing import Any, Self, cast

from dev_org.foundation.state.pg.pg_store import SCHEMA_SETUP_LOCK, PostgresStore

#: How each step of the set-up begins, in the order it runs.
EXPECTED_STEPS = (
    "SELECT pg_advisory_xact_lock(",
    "CREATE TABLE IF NOT EXISTS devorg_tasks (",
    "CREATE TABLE IF NOT EXISTS devorg_attempts (",
    "CREATE TABLE IF NOT EXISTS devorg_reservations (",
    "CREATE TABLE IF NOT EXISTS devorg_wait_conditions (",
    "CREATE TABLE IF NOT EXISTS devorg_events (",
    "CREATE OR REPLACE FUNCTION devorg_events_deny_delete()",
    "DROP TRIGGER IF EXISTS devorg_events_no_delete ON devorg_events",
    "CREATE TRIGGER devorg_events_no_delete BEFORE DELETE ON devorg_events",
    "CREATE INDEX IF NOT EXISTS devorg_events_attempt ON devorg_events (",
    "CREATE TABLE IF NOT EXISTS devorg_knowledge_records (",
    "CREATE TABLE IF NOT EXISTS devorg_operations (",
    "CREATE TABLE IF NOT EXISTS devorg_sessions (",
    "CREATE TABLE IF NOT EXISTS devorg_dependency_edges (",
    "CREATE TABLE IF NOT EXISTS devorg_backlog_tasks (",
    "CREATE TABLE IF NOT EXISTS devorg_schema_version (",
    "INSERT INTO devorg_schema_version (",
    "COMMIT",
)


#: A new table is an entry in the list of statements, never more lines in the
#: function that runs them.
LONGEST_SETUP_FUNCTION = 80


class RecordingConnection:
    """Stands in for a connection and its cursor, and keeps every step."""

    def __init__(self) -> None:
        self.steps: list[str] = []
        self.parameters: list[tuple[object, ...]] = []

    def cursor(self) -> Self:
        return self

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def execute(self, sql: str, parameters: tuple[object, ...] = ()) -> None:
        self.steps.append(" ".join(sql.split()))
        self.parameters.append(parameters)

    def commit(self) -> None:
        self.steps.append("COMMIT")


def test_the_schema_setup_runs_the_same_statements_in_the_same_order() -> None:
    conn = RecordingConnection()
    PostgresStore(cast("Any", conn))
    beginnings = tuple(
        step[: len(expected)] for step, expected in zip(conn.steps, EXPECTED_STEPS, strict=True)
    )
    assert beginnings == EXPECTED_STEPS
    assert conn.parameters[0] == (SCHEMA_SETUP_LOCK,)


def test_the_schema_setup_function_stays_short() -> None:
    lines, _ = inspect.getsourcelines(vars(PostgresStore)["_ensure_schema"])
    assert len(lines) <= LONGEST_SETUP_FUNCTION
