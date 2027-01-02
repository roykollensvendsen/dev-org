"""One attempt's events are found by an index, not by reading the whole log (issue #6750).

``dev-org status`` asks for the events of each running delivery several times.
Without an index each question read every event on the hub, over 1 GB, and the
status took minutes. These tests need a real PostgreSQL and skip without one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import _pg
import psycopg
import pytest

from dev_org.foundation.state import PostgresStore
from dev_org.foundation.state.models import Event
from dev_org.foundation.state.pg import pg_migrations

if TYPE_CHECKING:
    from collections.abc import Iterator

#: The query the store runs for one attempt's events.
_ATTEMPT_QUERY = "SELECT data FROM devorg_events WHERE data->>'attempt_id' = %s ORDER BY seq ASC"


@pytest.fixture
def store(pg_test_dsn: str | None) -> Iterator[PostgresStore]:
    """A store on this run's disposable database, its tables empty."""
    if pg_test_dsn is None:
        pytest.skip("PostgreSQL is not reachable")
    conn = psycopg.connect(pg_test_dsn)
    try:
        opened = PostgresStore(conn)
        _pg.wipe_connection(conn, expected=_pg.dbname_of(pg_test_dsn))
        yield opened
    finally:
        conn.close()


def _event(number: int, attempt_id: str) -> Event:
    """One event of ``attempt_id``."""
    return Event(
        id=f"ev-{number}",
        event_type="task.progress",
        organization_id="o-1",
        project_id="p-1",
        task_id="t-1",
        attempt_id=attempt_id,
        source="test",
    )


def _plan(store: PostgresStore, attempt_id: str) -> str:
    """How PostgreSQL answers the attempt query when it may not read the whole table."""
    with store.conn.cursor() as cur:
        cur.execute("SET enable_seqscan = off")
        cur.execute("EXPLAIN " + _ATTEMPT_QUERY, (attempt_id,))
        rows = cur.fetchall()
        cur.execute("RESET enable_seqscan")
    return "\n".join(str(row[0]) for row in rows)


def test_opening_a_writer_store_indexes_events_by_attempt(store: PostgresStore) -> None:
    """After start-up, one attempt's events come through the index, in the order written."""
    for number in range(30):
        store.append_event(_event(number, f"a-{number % 3}"))
    assert "devorg_events_attempt" in _plan(store, "a-1")
    assert [event.id for event in store.events_for_attempt("a-1")] == [f"ev-{n}" for n in range(1, 30, 3)]


def test_migration_5_makes_the_index_on_an_older_hub(store: PostgresStore) -> None:
    """A hub whose index is missing gets it from migration 5."""
    with store.conn.cursor() as cur:
        cur.execute("DROP INDEX IF EXISTS devorg_events_attempt")
        cur.execute("DELETE FROM devorg_schema_version WHERE version >= 5")
    store.conn.commit()
    assert "devorg_events_attempt" not in _plan(store, "a-1")
    assert 5 in pg_migrations.migrate(store.conn, target=5)
    assert "devorg_events_attempt" in _plan(store, "a-1")
