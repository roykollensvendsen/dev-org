"""Whole backlog tasks and every change to them, in both stores (issue #4286).

Each test runs on the in-memory store and on the PostgreSQL store; the
PostgreSQL run skips with a reason when no test database is reachable.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import _pg
import psycopg
import pytest
from pydantic import ValidationError

from dev_org.foundation.state import InMemoryStore, PostgresStore
from dev_org.foundation.state.backlog_history import graph_at, tasks_at
from dev_org.foundation.state.backup import STORE_TABLES
from dev_org.foundation.state.models import BacklogTask
from dev_org.foundation.state.pg import pg_backlog, pg_migrations

if TYPE_CHECKING:
    from collections.abc import Iterator

    from dev_org.foundation.state.store import BacklogStore

DAY = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


def _connect(dsn: str | None) -> psycopg.Connection:
    if dsn is None:
        pytest.skip("PostgreSQL is not reachable; skipping the PostgreSQL run")
    try:
        return psycopg.connect(dsn)
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL is not reachable; skipping the PostgreSQL run")


@pytest.fixture(params=["memory", "postgres"])
def store(request: pytest.FixtureRequest, pg_test_dsn: str | None) -> Iterator[BacklogStore]:
    """Each store in turn, empty."""
    if request.param == "memory":
        yield InMemoryStore()
        return
    conn = _connect(pg_test_dsn)
    try:
        pg = PostgresStore(conn)
        _pg.wipe_connection(conn, expected=_pg.dbname_of(str(pg_test_dsn)))
        yield pg
    finally:
        conn.close()


def _task(task_id: str = "t-1", **fields: object) -> BacklogTask:
    values: dict[str, object] = {"id": task_id, "title": f"Task {task_id}", "author": "owner"}
    values.update(fields)
    return BacklogTask.model_validate(values)


def test_a_whole_task_is_saved_and_read_back(store: BacklogStore) -> None:
    """Every field of a task comes back as it was saved."""
    task = _task(
        text="The store keeps the whole text.",
        priority="P1",
        status="open",
        labels=["state", "slice"],
        dependencies=["t-0"],
        tracker_numbers={"github": 4286, "linear": 12},
    )
    store.save_backlog_task(task, by="owner", at=DAY)
    assert store.get_backlog_task("t-1") == task
    assert store.all_backlog_tasks() == [task]
    assert store.get_backlog_task("t-missing") is None


def test_each_change_adds_a_row_of_what_when_and_who(store: BacklogStore) -> None:
    """The first save keeps every field; a later one only what changed; a same save none."""
    store.save_backlog_task(_task(), by="owner", at=DAY)
    second = store.save_backlog_task(_task(status="closed"), by="agent-1", at=DAY + timedelta(hours=1))
    again = store.save_backlog_task(_task(status="closed"), by="agent-1", at=DAY + timedelta(hours=2))
    changes = store.backlog_changes()
    assert again is None
    assert len(changes) == 2
    assert changes[0].changed["title"] == "Task t-1"
    assert changes[1] == second
    assert (changes[1].changed, changes[1].changed_by, changes[1].changed_at) == (
        {"status": "closed"},
        "agent-1",
        DAY + timedelta(hours=1),
    )


def test_the_graph_of_an_earlier_day_is_rebuilt_from_the_changes(store: BacklogStore) -> None:
    """Replaying the kept rows gives the graph and tasks as they stood at that time."""
    store.save_backlog_task(_task("a"), by="owner", at=DAY)
    store.save_backlog_task(_task("b", dependencies=["a"]), by="owner", at=DAY)
    store.save_backlog_task(_task("c", dependencies=["b"]), by="owner", at=DAY + timedelta(days=1))
    store.save_backlog_task(_task("b"), by="owner", at=DAY + timedelta(days=2))
    changes = store.backlog_changes()
    assert graph_at(changes, DAY) == {"a": (), "b": ("a",)}
    assert graph_at(changes, DAY + timedelta(days=1)) == {"a": (), "b": ("a",), "c": ("b",)}
    assert graph_at(changes, DAY + timedelta(days=2)) == {"a": (), "b": (), "c": ("b",)}
    assert graph_at(changes, DAY - timedelta(days=1)) == {}
    assert tasks_at(changes, DAY + timedelta(days=2)) == {t.id: t for t in store.all_backlog_tasks()}


def test_no_caller_can_alter_a_kept_change_in_either_store(store: BacklogStore) -> None:
    """A change row refuses a new value, and editing a copy leaves the kept row as it was."""
    returned = store.save_backlog_task(_task(), by="owner", at=DAY)
    assert returned is not None
    with pytest.raises(ValidationError):
        returned.changed_by = "someone"
    returned.changed["title"] = "rewritten"
    store.backlog_changes()[0].changed["status"] = "rewritten"
    kept = store.backlog_changes()[0]
    assert (kept.changed["title"], kept.changed["status"], kept.changed_by) == ("Task t-1", "open", "owner")


def test_a_kept_change_row_can_never_be_changed_or_deleted(pg_test_dsn: str | None) -> None:
    """The database refuses an UPDATE or DELETE of a change row."""
    conn = _connect(pg_test_dsn)
    try:
        pg = PostgresStore(conn)
        _pg.wipe_connection(conn, expected=_pg.dbname_of(str(pg_test_dsn)))
        pg.save_backlog_task(_task(), by="owner", at=DAY)
        for statement in (
            "UPDATE devorg_backlog_changes SET changed_by = 'someone'",
            "DELETE FROM devorg_backlog_changes",
        ):
            with pytest.raises(psycopg.errors.RaiseException), conn.cursor() as cur:
                cur.execute(statement)
            conn.rollback()
        assert len(pg.backlog_changes()) == 1
    finally:
        conn.close()


def test_the_backlog_migration_creates_the_tables_and_twice_changes_nothing(pg_test_dsn: str | None) -> None:
    """Migration 3 brings the tables; running it again adds no version and keeps the rows."""
    conn = _connect(pg_test_dsn)
    try:
        pg = PostgresStore(conn)
        _pg.wipe_connection(conn, expected=_pg.dbname_of(str(pg_test_dsn)))
        with conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS devorg_backlog_tasks, devorg_backlog_changes")
            pg_migrations.ensure_version_table(cur)
        conn.commit()
        assert 3 in pg_migrations.migrate(conn)
        pg.save_backlog_task(_task(), by="owner", at=DAY)
        assert pg_migrations.migrate(conn) == []
        with conn.cursor() as cur:
            cur.execute(pg_backlog.SCHEMA_SQL)  # the step itself, run a second time
        conn.commit()
        assert pg_migrations.current_version(conn) == pg_migrations.MIGRATIONS[-1].version
        assert [t.id for t in pg.all_backlog_tasks()] == ["t-1"]
        assert len(pg.backlog_changes()) == 1
    finally:
        conn.close()


def test_the_backlog_tables_are_part_of_the_backup() -> None:
    """The backup takes both new tables, as it takes every store table."""
    assert {pg_backlog.TASKS_TABLE, pg_backlog.CHANGES_TABLE} <= set(STORE_TABLES)
    assert any(m.version == 3 and m.sql == pg_backlog.SCHEMA_SQL for m in pg_migrations.MIGRATIONS)
