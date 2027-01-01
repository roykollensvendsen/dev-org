"""Opens the hub's durable record store, the one way every caller does (issue #4219).

The durable record store is the PostgreSQL database every delivery is
recorded in. Only the hub reaches it directly (issue #211, specification
7.1): a machine without hub credentials gets ``None`` before any connection
is tried, and so does a machine whose database does not answer.

The command door, the service, the steer evidence and the delivery sink all
open the store here, and each keeps only the narrow contract it uses.
"""

from __future__ import annotations

import psycopg

from dev_org.foundation.state.pg.pg_store import PostgresStore
from dev_org.foundation.support.profile import ProfileError, hub_credentialed, require_hub_dsn
from dev_org.foundation.support.redaction import hide_password

# What "the hub's store cannot be reached" means: no usable DSN, a database
# that refuses or errs, or a network that fails.
UNREACHABLE = (ProfileError, psycopg.Error, OSError)
# A value the database can never hold, such as a zero byte in a text: the store is up.
REFUSED_VALUE = (psycopg.DataError,)


class StoreRefusedError(ConnectionError):
    """The store refused a connection; the message never holds its password (LOG-R30)."""


def connect(dsn: str) -> psycopg.Connection:
    """A connection to the store at ``dsn``, or an error that names no password.

    The database's own message can repeat the connection string, so it is
    masked here, and the original error is dropped rather than chained.
    """
    try:
        return psycopg.connect(dsn)
    except (psycopg.Error, OSError) as error:
        raise StoreRefusedError(hide_password(str(error), dsn)) from None


def open_hub_store(*, read_only: bool = False, reconnect: bool = False) -> PostgresStore | None:
    """The hub's record store; None without hub credentials or when it is unreachable.

    ``read_only`` builds a store that performs no DDL, so a read never creates
    tables or recreates the append-only trigger (issue #169). ``reconnect``
    lets the store reopen a connection the server closed (issue #4119).
    """
    if not hub_credentialed():
        return None
    try:
        dsn = require_hub_dsn()
        conn = connect(dsn)
        again = (lambda: connect(dsn)) if reconnect else None
        return PostgresStore(conn, read_only=read_only, reconnect=again)
    except UNREACHABLE:
        return None
