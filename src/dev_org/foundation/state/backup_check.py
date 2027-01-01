"""Backup check: prove the newest dump restores, into a database of its own (ADR-DEV-046).

The night watch backs the durable store up each day and keeps seven dumps
(``dev_org.entries.commands.backup``), but nothing restored one, so a backup was never
known to work. The owner decided on 25 December 2026 that a backup counts only
when a restore of it has been tried: this module is that try.

The check restores the newest dump into a database of its own — a fresh,
disposable database created on the store's own server — counts the rows of
each store table there, compares them with the rows the dump file holds, and
drops that database again. The real store is only ever used to reach the same
server; the restore and the row counts run against the disposable database, so
the store is never written to. A dump passes when the restore succeeds, every
store table comes back, and each holds the rows the dump holds; the row counts
are the evidence, returned as :class:`CheckResult`.

Staleness lives here too: the newest dump is checked against
:data:`MAX_DUMP_AGE_DAYS`, so a backup that is no longer current is named
rather than silently trusted.
"""

from __future__ import annotations

import contextlib
import os
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast

import psycopg
from psycopg import conninfo, sql

from dev_org.foundation.state.backup import STORE_TABLES, BackupError, BackupService
from dev_org.foundation.state.pg.pg_store import PostgresStore

if TYPE_CHECKING:
    from pathlib import Path

#: How old the newest dump may be and still count: two days (ADR-DEV-046).
MAX_DUMP_AGE_DAYS = 2

#: The dump files a check looks at, the same shape ``commands.backup`` writes.
_DUMP_GLOB = "store-*.dump"

#: The database names this module makes, and only these are ever dropped.
_DISPOSABLE_PREFIX = "devorg_backupcheck_"


@dataclass(frozen=True)
class CheckResult:
    """The measured outcome of one backup check (ADR-DEV-046).

    ``counts`` holds, per store table, the number of rows the restored
    database holds — what the dump holds. ``ok`` is true when the restore
    succeeded and every store table came back.
    """

    dump: str
    seconds: float
    ok: bool
    counts: dict[str, int]
    detail: str


class BackupCheck:
    """Restore the newest dump into a disposable database and verify it.

    ``service`` is the restore engine (a :class:`~dev_org.foundation.state.backup.BackupService`);
    a caller injects a fake so a test never touches a real database.
    """

    def __init__(self, service: BackupService | None = None) -> None:
        """Bind the check to a restore service; a plain one when none is given."""
        self._service = service or BackupService()

    @staticmethod
    def newest_dump(directory: Path) -> Path | None:
        """The newest dated dump in ``directory``, or None when none exists.

        The dump names are chronological (``store-YYYYmmdd-HHMMSS.dump``), so a
        descending lexicographic sort is also newest-first.
        """
        try:
            dumps = [p for p in directory.glob(_DUMP_GLOB) if p.is_file()]
        except OSError:
            return None
        return max(dumps, key=lambda p: p.name) if dumps else None

    @staticmethod
    def dump_age_days(path: Path, now: datetime) -> float:
        """How old a dump is, in days, from its file's last-modified time."""
        age = now - datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
        return age.total_seconds() / 86400.0

    def check(
        self,
        *,
        dsn: str,
        path: Path,
        pgpass_path: Path | None = None,
    ) -> CheckResult:
        """Restore ``path`` into a disposable database, compare its rows, drop it.

        A fresh database is created on the server the store's ``dsn`` names, the
        dump is restored into it (``wipe_tables`` applies only there), each store
        table's rows are counted and compared with the rows the dump file holds,
        and the database is removed again — so the real store is never written
        to. ``pgpass_path`` is an optional mode 600 file for the fresh
        database's credential, kept off the tool command line (t-GH-276).

        A dump that cannot be read or restored, a missing store table, or a
        table whose count differs from the dump's is returned as ``ok=False``,
        and so is a server that will not give a disposable database.
        """
        fresh: str | None = None
        wrote: str | None = None
        try:
            expected = self._service.dump_row_counts(path)
            fresh = _create_disposable_dsn(dsn)
            if pgpass_path is not None:
                wrote = self._service.write_pgpass(dsn=fresh, path=pgpass_path)
            restored = self._service.restore(dsn=fresh, path=path, wipe_tables=True, pgpass_file=wrote)
            counts = _row_counts(fresh)
        except (BackupError, psycopg.Error, OSError) as error:
            detail = f"the check failed: {error}"
            return CheckResult(dump=path.name, seconds=0.0, ok=False, counts={}, detail=detail)
        finally:
            _clean_up(pgpass_path if wrote is not None else None, fresh)
        problem = compare_counts(expected, counts)
        return CheckResult(
            dump=path.name,
            seconds=restored.seconds,
            ok=problem is None,
            counts=counts,
            detail=problem or "restored; every table holds the rows the dump holds",
        )


def compare_counts(expected: dict[str, int], restored: dict[str, int]) -> str | None:
    """What differs between the dump's rows and the restored rows, or None.

    Every store table must come back, and every table the dump holds data for
    must hold the same number of rows after the restore.
    """
    missing = [table for table in STORE_TABLES if table not in restored]
    if missing:
        return f"the restore did not reproduce every store table: missing {', '.join(missing)}"
    differ = [
        f"{table} {restored.get(table, 0)} of {count}"
        for table, count in sorted(expected.items())
        if restored.get(table, 0) != count
    ]
    if differ:
        return f"the restored rows differ from the dump: {', '.join(differ)}"
    return None


def _clean_up(pgpass_path: Path | None, fresh: str | None) -> None:
    """Remove the password file and the disposable database, when made."""
    if pgpass_path is not None:
        with contextlib.suppress(OSError):
            pgpass_path.unlink()
    if fresh is not None:
        _drop_disposable_dsn(fresh)


def _create_disposable_dsn(source_dsn: str) -> str:
    """A brand-new database on the store's own server; return its DSN.

    The database is a database of its own: a fresh, unique name this module made
    (``devorg_backupcheck_<pid>_<hex>``), never the store's ``devorg`` or any
    server database. Created through the maintenance ``postgres`` database so the
    store's credentials reach the same server.
    """
    params: dict[str, str | int | None] = conninfo.conninfo_to_dict(source_dsn)
    name = f"{_DISPOSABLE_PREFIX}{os.getpid()}_{secrets.token_hex(3)}"
    with psycopg.connect(
        conninfo.make_conninfo(**_clean(params, dbname="postgres")), autocommit=True
    ) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    fresh = conninfo.make_conninfo(**_clean(params, dbname=name))
    try:
        _set_up_store_schema(fresh)
    except psycopg.Error:
        _drop_disposable_dsn(fresh)
        raise
    return fresh


def _set_up_store_schema(fresh_dsn: str) -> None:
    """Give the disposable database the store's schema before the restore.

    A dump holds the store's tables but not the trigger functions they call
    (the append-only guard of the event log, issue #154, and the backlog's), so
    a restore into an empty database fails on those triggers. Opening a store
    there installs the functions; the restore then drops and recreates the tables.
    """
    with psycopg.connect(fresh_dsn) as conn:
        PostgresStore(conn)


def _drop_disposable_dsn(fresh_dsn: str) -> None:
    """Drop a database this module made; never touch any other."""
    params: dict[str, str | int | None] = conninfo.conninfo_to_dict(fresh_dsn)
    name = str(params.get("dbname") or "")
    if not name.startswith(_DISPOSABLE_PREFIX):
        return
    try:
        with psycopg.connect(
            conninfo.make_conninfo(**_clean(params, dbname="postgres")), autocommit=True
        ) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    except psycopg.Error, OSError:
        return  # a leftover disposable database is dropped by a later run


def _clean(params: dict[str, str | int | None], *, dbname: str) -> dict[str, str]:
    """The connection parameters with empty values dropped and the DB set.

    Cast to a string dictionary for the connection-builder's ``**`` kwargs, the
    same shape the backup service's own ``_dsn_without_password`` passes it; the
    values are the connection string's own, never user input.
    """
    kept = {key: value for key, value in params.items() if value is not None}
    kept["dbname"] = dbname
    return cast("dict[str, str]", kept)


def _row_counts(dsn: str) -> dict[str, int]:
    """Each store table's row count in ``dsn``; a missing table is left out.

    One connection per table so a query against a table the restore did not
    create (the missing-table failure) cannot abort the others' transactions.
    """
    counts: dict[str, int] = {}
    for table in STORE_TABLES:
        try:
            with psycopg.connect(dsn) as conn, conn.cursor() as cur:
                cur.execute(sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(table)))
                row = cur.fetchone()
                counts[table] = int(row[0]) if row is not None else 0
        except psycopg.Error:
            continue
    return counts


__all__ = [
    "MAX_DUMP_AGE_DAYS",
    "BackupCheck",
    "CheckResult",
]
