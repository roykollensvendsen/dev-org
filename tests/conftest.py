"""Test-wide fixtures for the PostgreSQL-backed suite (t-GH-166).

The five PostgreSQL test modules connect through a disposable database
provisioned once per worker process and dropped when the run ends. The
``pg_test_dsn`` session fixture is the single place that owns that lifecycle:
it provisions the database (via ``_pg``), hands its DSN to any fixture that
needs it, and drops the database on teardown. ``dev-org check`` and CI run the
same pytest configuration, so they share this isolation.
"""

from __future__ import annotations

import _pg
import pytest


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark every test that needs the disposable database as ``db``.

    The required PR checks split into a fast unit job and a PostgreSQL job
    (issue #265). A test declares its database need by using the
    ``pg_test_dsn`` fixture (directly or through another fixture), so the
    marker is derived here instead of being repeated on every test: a new
    database test is in the PostgreSQL job the day it is written, and the
    unit job never tries to reach a database.
    """
    for item in items:
        if "pg_test_dsn" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.db)


@pytest.fixture(scope="session")
def pg_test_dsn() -> str | None:
    """The DSN of this run's disposable database, provisioned and then dropped.

    One disposable database per worker process, created from the server in the
    base DSN and never the operational ``devorg``. ``None`` when the server is
    unreachable, so the durable-store tests skip as they always have. The
    database is created on first use and dropped when the session ends.
    """
    dsn = _pg.create_disposable_dsn()
    yield dsn
    if dsn is not None:
        _pg.drop_disposable_dsn(dsn)
