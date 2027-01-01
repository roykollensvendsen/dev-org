"""The door a command opens the durable log store through (issue #4060).

The durable log store is the PostgreSQL record of every delivery. Most
commands need only this door, so they import it here instead of the whole
loop service and everything that service imports.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.service.hosts.hub_store import open_hub_store

if TYPE_CHECKING:
    from dev_org.foundation.state.models import Task
    from dev_org.foundation.state.pg.pg_store import PostgresStore
    from dev_org.foundation.state.store import TaskStore


def open_store(*, read_only: bool = False) -> PostgresStore | None:
    """A PostgresStore on the durable log; None when it is unreachable.

    ``read_only`` (true for the pure observer commands) constructs a store
    that performs no DDL (issue #169). Direct store reach is hub-only (issue
    #211): :func:`dev_org.service.hosts.hub_store.open_hub_store` refuses a node or session
    before any connection, so they go through the control-plane API instead.
    """
    return open_hub_store(read_only=read_only)


def task_of(store: TaskStore | None, number: str) -> Task | None:
    """The stored task an issue number stands for, or None."""
    if store is None:
        return None
    for task in store.all_tasks():
        if task.external_id == number or _status_number(task.id) == number:
            return task
    return None


def _status_number(task_id: str) -> str | None:
    """The issue number a stored task id names, or None (``t-GH-<number>``)."""
    if task_id.startswith("t-GH-"):
        number = task_id.removeprefix("t-GH-")
        if number.isdigit():
            return number
    return None
