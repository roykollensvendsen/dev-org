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
modules and the ``conftest.py`` teardown:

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
as before — except in CI, where a provisioning failure raises instead of
letting the durable-store evidence silently skip (t-GH-257).
"""

from __future__ import annotations

import contextlib
import os
import re
import secrets

import psycopg
from psycopg import conninfo

from dev_org.core.delivery.attempts.attempt_claim import pid_alive
from dev_org.foundation.state.backup import STORE_TABLES

#: The operational database, where pilot history lives (and which a test run
#: must never touch). All five modules shared this name in their default DSN
#: before the isolation work; it is now protected.
OPERATIONAL_DBNAME = "devorg"

#: Database names that are never a disposable target: pilot history itself
#: and the server's own system databases, any of which a stray TRUNCATE,
#: DROP TABLE, or DROP DATABASE must never reach.
PROTECTED_DBNAMES = frozenset({OPERATIONAL_DBNAME, "postgres", "template0", "template1"})

#: The names ``create_disposable_dsn`` makes: the process id, then a random part.
DISPOSABLE_NAME = re.compile(r"devorg_test_(?P<pid>[0-9]{1,9})_[0-9a-f]{6}")

#: Host names that mean this machine; a socket folder (``/...``) does too.
LOCAL_HOSTS = frozenset({"", "localhost", "127.0.0.1", "::1"})

#: The variable CI sets to the test server's connection string. The source
#: keeps no password (issue #270): without it, or ``DEVORG_PG_DSN``, the
#: database tests skip with :data:`SKIP_REASON`.
TEST_DSN_ENV = "DEVORG_TEST_PG_DSN"

#: Why a database test skipped, in plain words.
SKIP_REASON = f"no test database: set {TEST_DSN_ENV} to a PostgreSQL connection string"


def base_dsn() -> str | None:
    """The configured base DSN: the server the test evidence runs against, or None."""
    return os.environ.get("DEVORG_PG_DSN") or os.environ.get(TEST_DSN_ENV) or None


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
    operational ``devorg`` database or a server system database, or when a
    destructive helper is pointed at a database other than the one provisioned
    for this run. A test whose DSN resolves to one of these fails loudly here,
    never silently destroying pilot history.
    """


class ProvisioningError(RuntimeError):
    """A required database integration lane could not be provisioned.

    Raised instead of a silent skip when the integration is explicitly
    required: an operator configured a base DSN (``DEVORG_PG_DSN``) or CI is
    set. A misconfigured integration lane must fail visibly rather than
    quietly drop the durable-store evidence. Without an explicit DSN and
    outside CI the tests skip as they always have.
    """


def refuse_operational(dbname: str, *, action: str, expected: str | None = None) -> None:
    """Raise when ``action`` (TRUNCATE / DROP) would touch a non-disposable database.

    The heart of the guard: a destructive step that reaches the operational
    database ``devorg`` or a server database by name is an error, not a
    silent wipe. When ``expected`` is given (the database provisioned for this
    run), the destructive step must target exactly it: any other database is
    refused, so a test pointed at an unlisted but non-disposable database
    fails loudly instead of wiping it.
    """
    if dbname in PROTECTED_DBNAMES:
        message = (
            f"refusing to {action}: {dbname!r} is protected. "
            f"Verification uses its own disposable database and must not {action} "
            f"the operational {OPERATIONAL_DBNAME!r} history or a server database."
        )
        raise OperationalDatabaseError(message)
    if expected is not None and dbname != expected:
        message = (
            f"refusing to {action}: {dbname!r} is not the disposable database "
            f"provisioned for this run ({expected!r}). A destructive helper accepts "
            f"only the database it was given."
        )
        raise OperationalDatabaseError(message)


def _on_this_machine(conn: psycopg.Connection) -> bool:
    """Whether the server is local, so a process id in a name can be checked here."""
    host = conn.info.host
    return host.startswith("/") or host in LOCAL_HOSTS


def is_leftover(name: str) -> bool:
    """Whether ``name`` is a disposable database whose process is gone."""
    match = DISPOSABLE_NAME.fullmatch(name)
    return match is not None and not pid_alive(int(match["pid"]))


def drop_leftovers(conn: psycopg.Connection) -> None:
    """Drop every disposable database whose test run is no longer alive.

    A killed run never reaches its own teardown, so the next run removes what
    it left (issue #2842). Only a name this module makes is considered, so the
    operational database is never a candidate. On a server on another machine
    nothing is dropped: a live run there would look dead from here. ``conn``
    must be autocommitting. A failed drop is left for the next run: it must
    not stop this one.
    """
    if not _on_this_machine(conn):
        return
    names = [row[0] for row in conn.execute("SELECT datname FROM pg_database")]
    for name in filter(is_leftover, names):
        refuse_operational(name, action="DROP DATABASE")
        with contextlib.suppress(psycopg.Error):
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def create_disposable_dsn() -> str | None:
    """Provision a disposable database for a test run and return its DSN.

    Databases left behind by runs that are gone are dropped first.

    Created from the base DSN's server with a fresh, unique test-database
    name; the database is never the operational ``devorg``. ``None`` is
    returned when the server is unreachable so the caller skips, exactly as
    the durable-store tests skip without a database — but only when no base
    DSN was configured explicitly and CI is not set. With ``DEVORG_PG_DSN``
    set, or whenever ``CI`` is set, a provisioning failure raises
    ``ProvisioningError`` instead of silently skipping, so a required
    database integration job (CI) fails visibly. The name never collides
    with a previous or a parallel worker run. The caller owns teardown
    (drop_disposable_dsn).
    """
    base = base_dsn()
    if base is None:
        return None
    name = f"devorg_test_{os.getpid()}_{secrets.token_hex(3)}"
    # CREATE DATABASE cannot run inside a transaction block, so the admin
    # connection is autocommitting. It connects to the server's ``postgres``
    # database, never the operational one, and touches only disposable DBs.
    try:
        with psycopg.connect(_with_dbname(base, "postgres"), autocommit=True) as conn:
            drop_leftovers(conn)
            conn.execute(f'CREATE DATABASE "{name}"')
    except Exception as error:  # noqa: BLE001 - any failure to reach the server
        # In an explicit integration lane (DEVORG_PG_DSN set) or in CI the
        # database evidence must not be dropped silently: a provisioning
        # failure fails the run visibly instead of the tests skipping.
        # Otherwise (an ad-hoc local run with no database at all) the caller
        # skips, exactly as it always has.
        if base is not None or os.environ.get("CI"):
            msg = f"required database integration could not be provisioned: {error}"
            raise ProvisioningError(msg) from None
        return None
    return _with_dbname(base, name)


def drop_disposable_dsn(dsn: str) -> None:
    """Drop the disposable database for this run's teardown.

    Refuses (after the same guard) if it is somehow pointed at a protected
    database, so even teardown cannot remove pilot history. A teardown
    failure is swallowed: it must not turn a passing evidence run red over a
    cleanup lull, and the database has a unique name so it never collides.
    ``FORCE`` closes a connection a test left open; without it the server
    refuses the drop and the database stays behind (issue #2842).
    """
    name = dbname_of(dsn)
    refuse_operational(name, action="DROP DATABASE")
    try:
        with psycopg.connect(_with_dbname(dsn, "postgres"), autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    except Exception:  # noqa: BLE001 - cleanup must not break a passing run
        return


def wipe(dsn: str) -> None:
    """Empty every store table so a test starts clean (through the guard).

    Uses ``TRUNCATE``, not ``DELETE``: the event table is append-only at the
    storage layer (a DELETE trigger refuses any delete, issue #154), and
    TRUNCATE is the sanctioned path for a staged reset — on the disposable
    database. The guard refuses the operational database and any database
    other than the one the DSN names before any TRUNCATE.
    """
    refuse_operational(dbname_of(dsn), action="TRUNCATE", expected=dbname_of(dsn))
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        # The table names are a fixed, private allowlist, not user input.
        cur.execute(f"TRUNCATE {', '.join(STORE_TABLES)} RESTART IDENTITY")


def wipe_connection(conn: psycopg.Connection, *, expected: str | None = None) -> None:
    """Empty every store table on an already-open connection (through the guard).

    ``expected`` is the disposable database this run provisioned; when given,
    the connection must be to exactly that database, so a helper pointed at an
    unlisted but non-disposable database fails loudly.
    """
    refuse_operational(str(conn.info.dbname), action="TRUNCATE", expected=expected)
    with conn.cursor() as cur:
        # The table names are a fixed, private allowlist, not user input.
        cur.execute(f"TRUNCATE {', '.join(STORE_TABLES)} RESTART IDENTITY")
    conn.commit()


def drop_tables(dsn: str) -> None:
    """Drop the store's tables so a restore recreates them (through the guard).

    The A39 "after a loss" scenario: the tables are gone and a restore brings
    them back. Only ever on the disposable database; the guard refuses the
    operational one and any other database first.
    """
    refuse_operational(dbname_of(dsn), action="DROP TABLE", expected=dbname_of(dsn))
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
    "drop_leftovers",
    "drop_tables",
    "is_leftover",
    "refuse_operational",
    "wipe",
    "wipe_connection",
]
