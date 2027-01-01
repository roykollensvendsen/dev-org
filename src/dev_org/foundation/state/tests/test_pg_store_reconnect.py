"""A store whose connection the server closed opens a new one (issue #4119).

On 25.12 the database crashed and recovered within a minute, but the loop
kept its closed connection and failed every look for 25 minutes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Self, cast

from dev_org.foundation.state.pg.pg_store import PostgresStore

if TYPE_CHECKING:
    from psycopg import Connection


class _Cursor:
    def __init__(self, conn: _Conn) -> None:
        self._conn = conn

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def execute(self, _sql: str, _params: object = None) -> None:
        if self._conn.closed:
            msg = "the connection is closed"
            raise RuntimeError(msg)
        self._conn.queries += 1

    def fetchone(self) -> None:
        return None


class _Conn:
    """A stand-in connection that the server can drop."""

    def __init__(self) -> None:
        self.closed = False
        self.queries = 0

    def cursor(self) -> _Cursor:
        return _Cursor(self)


def test_a_dropped_connection_is_reopened_at_the_next_look() -> None:
    """AC2: the first connection drops once; the next look reads on a new one."""
    first, second = _Conn(), _Conn()
    store = PostgresStore(_as_conn(first), read_only=True, reconnect=lambda: _as_conn(second))
    assert store.get_task("t-1") is None
    first.closed = True  # the database crashed and closed the connection
    assert store.get_task("t-1") is None
    assert first.queries == 1
    assert second.queries == 1


def test_without_a_way_to_reconnect_the_closed_connection_stays() -> None:
    """AC2: a store given only a connection keeps it, as before."""
    only = _Conn()
    store = PostgresStore(_as_conn(only), read_only=True)
    only.closed = True
    assert store.conn is _as_conn(only)


def _as_conn(conn: _Conn) -> Connection[Any]:
    return cast("Connection[Any]", conn)
