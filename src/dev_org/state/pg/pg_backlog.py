"""The backlog's tasks and their kept changes in PostgreSQL (issue #4286).

``devorg_backlog_tasks`` holds each task as it stands now, one JSON row per
task. ``devorg_backlog_changes`` holds one row per change: what changed, when
and who did it. A trigger refuses an UPDATE or DELETE of a change row, so the
history can only grow. ``TRUNCATE`` stays possible for a staged reset.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from dev_org.state import backlog_history
from dev_org.state.models import BacklogChange, BacklogTask, PullRequestCopy

if TYPE_CHECKING:
    from datetime import datetime

    from psycopg import Connection, Cursor

TASKS_TABLE = "devorg_backlog_tasks"
CHANGES_TABLE = "devorg_backlog_changes"

#: The tables and the guard, each statement safe to run again.
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS devorg_backlog_tasks (
    id TEXT PRIMARY KEY,
    data JSONB NOT NULL
);
CREATE TABLE IF NOT EXISTS devorg_backlog_changes (
    seq BIGSERIAL PRIMARY KEY,
    task_id TEXT NOT NULL,
    changed_at TIMESTAMPTZ NOT NULL,
    changed_by TEXT NOT NULL,
    changed JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS devorg_backlog_changes_task ON devorg_backlog_changes (task_id, seq);
CREATE OR REPLACE FUNCTION devorg_backlog_changes_keep() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'devorg_backlog_changes is append-only: a kept change cannot be altered';
END;
$$;
DROP TRIGGER IF EXISTS devorg_backlog_changes_keep ON devorg_backlog_changes;
CREATE TRIGGER devorg_backlog_changes_keep
    BEFORE UPDATE OR DELETE ON devorg_backlog_changes
    FOR EACH ROW EXECUTE FUNCTION devorg_backlog_changes_keep();
"""


def ensure_backlog_tables(cur: Cursor[Any]) -> None:
    """Create the backlog's tables and their guard when missing (idempotent)."""
    cur.execute(SCHEMA_SQL)


def save_task(
    conn: Connection[Any], task: BacklogTask, *, by: str, at: datetime, commit: bool
) -> BacklogChange | None:
    """Save a task and add its change row in one transaction; None when nothing changed."""
    old = get_task(conn, task.id)
    task = backlog_history.keeping_history(old, task)
    change = backlog_history.change_for(old, task, by=by, at=at)
    if change is None:
        return None
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO devorg_backlog_tasks (id, data) VALUES (%s, %s::jsonb) "
            "ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data",
            (task.id, json.dumps(task.model_dump(mode="json"))),
        )
        cur.execute(
            "INSERT INTO devorg_backlog_changes (task_id, changed_at, changed_by, changed) "
            "VALUES (%s, %s, %s, %s::jsonb)",
            (change.task_id, change.changed_at, change.changed_by, json.dumps(change.changed)),
        )
    if commit:
        conn.commit()
    return change


def get_task(conn: Connection[Any], task_id: str) -> BacklogTask | None:
    """The task as it stands now, or None."""
    with conn.cursor() as cur:
        cur.execute("SELECT data FROM devorg_backlog_tasks WHERE id = %s", (task_id,))
        row = cur.fetchone()
    return BacklogTask.model_validate(row[0]) if row is not None else None


def all_tasks(conn: Connection[Any]) -> list[BacklogTask]:
    """Every task, ordered by ID."""
    with conn.cursor() as cur:
        cur.execute("SELECT data FROM devorg_backlog_tasks ORDER BY id")
        rows = cur.fetchall()
    return [BacklogTask.model_validate(row[0]) for row in rows]


def all_changes(conn: Connection[Any]) -> list[BacklogChange]:
    """Every kept change, in the order it was added."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT task_id, changed_at, changed_by, changed FROM devorg_backlog_changes ORDER BY seq"
        )
        rows = cur.fetchall()
    return [
        BacklogChange(task_id=task_id, changed_at=changed_at, changed_by=changed_by, changed=changed)
        for task_id, changed_at, changed_by, changed in rows
    ]


#: The copies to read of the tracker's pull requests, one JSON row each (issue #4289).
PULLS_SQL = """
CREATE TABLE IF NOT EXISTS devorg_pull_requests (
    number INTEGER PRIMARY KEY,
    data JSONB NOT NULL
);
"""


def ensure_pull_request_table(cur: Cursor[Any]) -> None:
    """Create the table of pull request copies when missing (idempotent)."""
    cur.execute(PULLS_SQL)


def save_pull_request(conn: Connection[Any], copy: PullRequestCopy, *, commit: bool) -> bool:
    """Save the copy whole; False when the table already held it as it is."""
    if get_pull_request(conn, copy.number) == copy:
        return False
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO devorg_pull_requests (number, data) VALUES (%s, %s::jsonb) "
            "ON CONFLICT (number) DO UPDATE SET data = EXCLUDED.data",
            (copy.number, json.dumps(copy.model_dump(mode="json"))),
        )
    if commit:
        conn.commit()
    return True


def get_pull_request(conn: Connection[Any], number: int) -> PullRequestCopy | None:
    """The copy of that pull request, or None."""
    with conn.cursor() as cur:
        cur.execute("SELECT data FROM devorg_pull_requests WHERE number = %s", (number,))
        row = cur.fetchone()
    return PullRequestCopy.model_validate(row[0]) if row is not None else None


def all_pull_requests(conn: Connection[Any]) -> list[PullRequestCopy]:
    """Every copied pull request, ordered by number."""
    with conn.cursor() as cur:
        cur.execute("SELECT data FROM devorg_pull_requests ORDER BY number")
        rows = cur.fetchall()
    return [PullRequestCopy.model_validate(row[0]) for row in rows]


__all__ = [
    "CHANGES_TABLE",
    "PULLS_SQL",
    "SCHEMA_SQL",
    "TASKS_TABLE",
    "all_changes",
    "all_pull_requests",
    "all_tasks",
    "ensure_backlog_tables",
    "ensure_pull_request_table",
    "get_pull_request",
    "get_task",
    "save_pull_request",
    "save_task",
]
