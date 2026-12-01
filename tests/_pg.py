"""Disposable-database isolation for the PostgreSQL-backed tests (t-GH-166).

The five PostgreSQL test modules (``test_pg_store``, ``test_restart_recovery``,
``test_backup``, ``test_follow_stream``, ``test_a77_rest_mcp_equivalence``)
used to run their destructive setup (``TRUNCATE`` / ``DROP``) against the
operational ``devorg`` database that pilot history lives in. A live run
confirmed the loss: a sentinel task and event in ``devorg`` were deleted by a
plain test run, because ``TRUNCATE`` is not intercepted by the event log's
append-only delete trigger. Verification must never be able to destroy the
history it is meant to prove.

This module is the single source for that isolation, shared by the five
modules and the ``tests/conftest.py`` teardown:

- ``create_disposable_dsn()`` provisions one disposable database per worker
  process (created from the base DSN with the database swapped for a fresh
  unique test database, never ``devorg``) and caches it for the run.
- ``refuse_operational()`` is the guard: a destructive step (TRUNCATE, DROP
  TABLE, DROP DATABASE) raises instead of running whenever it targets the
  operational database or a server system database by name. A test pointed
  at ``devorg`` fails loudly; it does not wipe it.
- ``wipe`` / ``wipe_connection`` / ``drop_tables`` go through that guard, so
  no staging reset can reach the pilot history.

``dev-org check`` and CI run the same pytest configuration, so they inherit
the same disposable-database isolation: when a PostgreSQL is reachable the
suite provisions its own database, and when it is not the tests skip, exactly
as before.
"""

from __future__ import annotations

import os
import secrets

import psycopg
from psycopg import conninfo

from dev_org.state.backup import STORE_TABLES

#: The operational database, where pilot history lives (and which a test run
#: must never touch). All five modules shared this name in their default DSN
#: before the isolation work; it is now protected.
OPERATIONAL_DBNAME = "devorg"

#: Database names that are never a disposable target: pilot history itself
#: and the server's own system databases, any of which a stray TRUNCATE,
#: DROP TABLE, or DROP DATABASE must never reach.
PROTECTED_DBNAMES = frozenset({OPERATIONAL_DBNAME, "postgres", "template0", "template1"})

#: The default base DSN for the durable-store evidence. It names the server
#: (host, port, credentials) but its ``dbname`` is the operational one; the
#: provisioning below always swaps it for a disposable test database, so this
#: default is never connected to directly.
DEFAULT_BASE_DSN = "host=localhost port=5432 dbname=devorg user=postgres password=devorg"


def base_dsn() -> str:
    """The configured base DSN: the server the test evidence runs against."""
    return os.environ.get("DEVORG_PG_DSN", DEFAULT_BASE_DSN)


def dbname_of(dsn: str) -> str:
    """The database name a connection string points at."""
    params = conninfo.conninfo_to_dict(dsn)
    return params.get("dbname") or ""


def _with_dbname(dsn: str, dbname: str) -> str:
    """A copy of ``dsn`` pointing at ``dbname`` instead of its current one."""
    params = conninfo.conninfo_to_dict(dsn)
    params["dbname"] = dbname
    return conninfo.make_conninfo(**params)


class OperationalDatabaseError(RuntimeError):
    """A destructive setup step was refused because it targets a protected database.

    Raised (instead of wiping) when a TRUNCATE / DROP would reach the
    operational ``devorg`` database or a server system database. A test whose
    DSN resolves to one of these fails loudly here, never silently destroying
    pilot history.
    """


def refuse_operational(dbname: str, *, action: str) -> None:
    """Raise when ``action`` (TRUNCATE / DROP) would touch a protected database.

    The heart of the guard: a destructive step that reaches the operational
    database ``devorg`` or a server database by name is an error, not a
    silent wipe. A test whose DSN resolves to one of these fails loudly here
    instead of destroying history.
    """
    if dbname in PROTECTED_DBNAMES:
        message = (
            f"refusing to {action}: {dbname!r} is protected. "
            f"Verification uses its own disposable database and must not {action} "
            f"the operational {OPERATIONAL_DBNAME!r} history or a server database."
        )
        raise OperationalDatabaseError(message)


def create_disposable_dsn() -> str | None:
    """Provision a disposable database for a test run and return its DSN.

    Created from the base DSN's server with a fresh, unique test-database
    name; the database is never the operational ``devorg``. ``None`` is
    returned when the server is unreachable so the caller skips, exactly as
    the durable-store tests skip without a database. The name never collides
    with a previous or a parallel worker run, so a stale disposable database
    from a crashed run cannot be reached and another worker's data is
    untouched. The caller owns teardown (drop_disposable_dsn).
    """
    name = f"devorg_test_{os.getpid()}_{secrets.token_hex(3)}"
    # CREATE DATABASE cannot run inside a transaction block, so the admin
    # connection is autocommitting. It connects to the server's ``postgres``
    # database, never the operational one, and only creates the disposable DB.
    try:
        with psycopg.connect(_with_dbname(base_dsn(), "postgres"), autocommit=True) as conn:
            conn.execute(f'CREATE DATABASE "{name}"')
    except Exception:  # noqa: BLE001 - any failure to reach the server skips
        # A retry in the same run is no help; the caller skips the test.
        return None
    return _with_dbname(base_dsn(), name)


def drop_disposable_dsn(dsn: str) -> None:
    """Drop the disposable database for this run's teardown.

    Refuses (after the same guard) if it is somehow pointed at a protected
    database, so even teardown cannot remove pilot history. A teardown
    failure is swallowed: it must not turn a passing evidence run red over a
    cleanup lull, and the database has a unique name so it never collides.
    """
    name = dbname_of(dsn)
    refuse_operational(name, action="DROP DATABASE")
    try:
        with psycopg.connect(_with_dbname(dsn, "postgres"), autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
    except Exception:  # noqa: BLE001 - cleanup must not break a passing run
        return


def wipe(dsn: str) -> None:
    """Empty every store table so a test starts clean (through the guard).

    Uses ``TRUNCATE``, not ``DELETE``: the event table is append-only at the
    storage layer (a DELETE trigger refuses any delete, issue #154), and
    TRUNCATE is the sanctioned path for a staged reset — on the disposable
    database. The guard refuses the operational database before any TRUNCATE.
    """
    refuse_operational(dbname_of(dsn), action="TRUNCATE")
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        # The table names are a fixed, private allowlist, not user input.
        cur.execute(f"TRUNCATE {', '.join(STORE_TABLES)} RESTART IDENTITY")


def wipe_connection(conn: psycopg.Connection) -> None:
    """Empty every store table on an already-open connection (through the guard)."""
    refuse_operational(str(conn.info.dbname), action="TRUNCATE")
    with conn.cursor() as cur:
        # The table names are a fixed, private allowlist, not user input.
        cur.execute(f"TRUNCATE {', '.join(STORE_TABLES)} RESTART IDENTITY")
    conn.commit()


def drop_tables(dsn: str) -> None:
    """Drop the store's tables so a restore recreates them (through the guard).

    The A39 "after a loss" scenario: the tables are gone and a restore brings
    them back. Only ever on the disposable database; the guard refuses the
    operational one first.
    """
    refuse_operational(dbname_of(dsn), action="DROP TABLE")
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        # The table names are a fixed, private allowlist, not user input.
        for table in STORE_TABLES:
            cur.execute(f"DROP TABLE IF EXISTS {table}")


__all__ = [
    "OPERATIONAL_DBNAME",
    "PROTECTED_DBNAMES",
    "OperationalDatabaseError",
    "base_dsn",
    "create_disposable_dsn",
    "dbname_of",
    "drop_disposable_dsn",
    "drop_tables",
    "refuse_operational",
    "wipe",
    "wipe_connection",
]
