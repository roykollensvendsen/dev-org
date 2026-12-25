"""The door a command opens the durable log store through (issue #4060).

The durable log store is the PostgreSQL record of every delivery. Most
commands need only this door, so they import it here instead of the whole
loop service and everything that service imports.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.hub_store import open_hub_store

if TYPE_CHECKING:
    from dev_org.state.pg.pg_store import PostgresStore


def open_store(*, read_only: bool = False) -> PostgresStore | None:
    """A PostgresStore on the durable log; None when it is unreachable.

    ``read_only`` (true for the pure observer commands) constructs a store
    that performs no DDL (issue #169). Direct store reach is hub-only (issue
    #211): :func:`dev_org.hub_store.open_hub_store` refuses a node or session
    before any connection, so they go through the control-plane API instead.
    """
    return open_hub_store(read_only=read_only)
