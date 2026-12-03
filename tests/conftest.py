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


@pytest.fixture(scope="session")
def pg_test_dsn() -> str | None:
    """The DSN of this run's disposable database, provisioned and then dropped.

    One disposable database per worker process, created from the server in the
    base DSN and never the operational ``devorg``. ``None`` when the server is
    unreachable in an optional local lane, so the durable-store tests skip as
    they always have; an explicit DSN or CI makes provisioning fail instead.
    The database is created on first use and dropped when the session ends.
    """
    dsn = _pg.create_disposable_dsn()
    yield dsn
    if dsn is not None:
        _pg.drop_disposable_dsn(dsn)
