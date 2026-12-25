"""The door a command opens the durable log store through (issue #4060).

The durable log store is the PostgreSQL record of every delivery. Most
commands need only this door, so they import it here instead of the whole
loop service and everything that service imports.
"""

from __future__ import annotations

import psycopg

from dev_org.profile import ProfileError, hub_credentialed, require_hub_dsn
from dev_org.state.pg.pg_store import PostgresStore


def open_store(*, read_only: bool = False) -> PostgresStore | None:
    """A PostgresStore on the durable log; None when it is unreachable.

    ``read_only`` (true for the pure observer commands) constructs a store
    that performs no DDL, so a read never creates tables or recreates the
    append-only trigger (issue #169). A write path keeps the default and owns
    schema initialization on its fresh connection.

    Direct store reach is hub-only (issue #211, specification 7.1): without
    believable hub credentials this refuses, returning None before any
    database connection, so a node or session goes through the control-plane
    API instead.
    """
    if not hub_credentialed():
        return None
    try:
        conn = psycopg.connect(require_hub_dsn())
        return PostgresStore(conn, read_only=read_only)
    except ProfileError, psycopg.Error, OSError:
        return None
