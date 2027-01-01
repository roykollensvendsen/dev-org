"""Stores that start together set the database up in turn (issue #964).

Every write-path store makes sure its tables, function and trigger exist when
it opens. On 15 December three deliveries started in the same second and two
crashed with "tuple concurrently updated": two processes replaced the same
database function at once. These tests open several stores against one fresh
database at the same moment and show that every one of them opens cleanly.

They need a reachable PostgreSQL and skip without one, like the other
real-database evidence (see ``tests/_pg.py``).
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import _pg
import psycopg
import pytest

from dev_org.foundation.state import PostgresStore

if TYPE_CHECKING:
    from collections.abc import Iterator

#: How many stores race to set up the schema. Enough to make the old race
#: show up reliably, small enough to stay well under a server's connection cap.
STORES = 8

#: How many times the race is repeated, each on a brand-new database.
ROUNDS = 3


@pytest.fixture
def fresh_dsn(pg_test_dsn: str | None) -> Iterator[str]:
    """A brand-new disposable database with no schema in it yet.

    The race is sharpest on an empty database, where every store creates the
    tables as well as replacing the function, so each round gets its own.
    """
    if pg_test_dsn is None:
        pytest.skip("PostgreSQL is not reachable; skipping the real-store evidence")
    dsn = _pg.create_disposable_dsn()
    if dsn is None:
        pytest.skip("PostgreSQL is not reachable; skipping the real-store evidence")
    try:
        yield dsn
    finally:
        _pg.drop_disposable_dsn(dsn)


def _open_together(dsn: str, count: int) -> list[BaseException]:
    """Open ``count`` stores at the same moment and return every error raised."""
    connections = [psycopg.connect(dsn) for _ in range(count)]
    barrier = threading.Barrier(count)
    errors: list[BaseException] = []
    lock = threading.Lock()

    def open_store(conn: psycopg.Connection) -> None:
        barrier.wait()
        try:
            PostgresStore(conn)
        except BaseException as error:  # noqa: BLE001 - collected for the assertion
            with lock:
                errors.append(error)

    threads = [threading.Thread(target=open_store, args=(conn,)) for conn in connections]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
    finally:
        for conn in connections:
            conn.close()
    return errors


@pytest.mark.parametrize("round_no", range(ROUNDS))
def test_stores_opening_together_on_an_empty_database_all_succeed(fresh_dsn: str, round_no: int) -> None:
    """Several stores opening at once on an empty database all set it up and go on."""
    errors = _open_together(fresh_dsn, STORES)

    assert errors == [], f"round {round_no}: {len(errors)} store(s) failed: {errors!r}"
    with psycopg.connect(fresh_dsn) as conn:
        store = PostgresStore(conn, read_only=True)
        assert store.all_tasks() == []


def test_stores_opening_together_on_an_existing_schema_all_succeed(fresh_dsn: str) -> None:
    """With the schema already there, replacing the function at once still never fails."""
    with psycopg.connect(fresh_dsn) as conn:
        PostgresStore(conn)

    for _ in range(ROUNDS):
        errors = _open_together(fresh_dsn, STORES)
        assert errors == [], f"{len(errors)} store(s) failed: {errors!r}"
