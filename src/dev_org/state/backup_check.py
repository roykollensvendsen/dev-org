"""Try a backup: restore a dump into a database of its own and count its rows.

A backup counts only when a restore of it has been tried (issue #4284). The
check creates a scratch database next to the store, restores the dump there,
compares the rows of each table with what the dump holds, and drops the
scratch database again. The store's own database is only used to create and
drop the scratch one; nothing is ever restored into it.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, cast

import psycopg
from psycopg import conninfo, sql

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.state.backup import BackupService

#: The prefix of a scratch database, so a leftover one is easy to recognise.
SCRATCH_PREFIX = "devorg_backup_check_"


@dataclass
class CheckResult:
    """What one restore check found: the dump, the time it took and the result."""

    dump: str
    seconds: float
    ok: bool
    mismatches: dict[str, tuple[int, int]] = field(default_factory=dict)

    def detail(self) -> str:
        """One line: every table whose rows differ, as ``table dump=N restored=M``."""
        if self.ok:
            return "every table holds the rows the dump holds"
        return "; ".join(
            f"{table} dump={want} restored={got}" for table, (want, got) in self.mismatches.items()
        )


def with_dbname(dsn: str, dbname: str) -> str:
    """The same connection string, pointed at another database."""
    params = conninfo.conninfo_to_dict(dsn)
    params["dbname"] = dbname
    kept = cast("dict[str, str]", {key: value for key, value in params.items() if value is not None})
    return conninfo.make_conninfo(**kept)


def check_dump(*, dsn: str, path: Path, service: BackupService, pgpass_dir: Path) -> CheckResult:
    """Restore ``path`` into a scratch database, compare the rows, drop it again."""
    expected = service.dump_row_counts(path=path)
    name = f"{SCRATCH_PREFIX}{uuid.uuid4().hex[:10]}"
    scratch = with_dbname(dsn, name)
    pgpass = pgpass_dir / f".{name}.pgpass"
    started = time.monotonic()
    admin(dsn, sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        pgpass_file = service.write_pgpass(dsn=scratch, path=pgpass)
        service.restore(dsn=scratch, path=path, wipe_tables=False, pgpass_file=pgpass_file)
        found = row_counts(scratch, list(expected))
    finally:
        pgpass.unlink(missing_ok=True)
        admin(dsn, sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
    seconds = round(time.monotonic() - started, 3)
    mismatches = {t: (n, found.get(t, -1)) for t, n in expected.items() if found.get(t, -1) != n}
    return CheckResult(dump=path.name, seconds=seconds, ok=not mismatches, mismatches=mismatches)


def admin(dsn: str, statement: sql.Composed) -> None:
    """Run one database-level statement (create or drop) outside a transaction."""
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(statement)


def row_counts(dsn: str, tables: list[str]) -> dict[str, int]:
    """The rows each named table holds in the database ``dsn`` names."""
    counts: dict[str, int] = {}
    with psycopg.connect(dsn) as conn:
        for table in tables:
            row = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))).fetchone()
            counts[table] = int(row[0]) if row else 0
    return counts


__all__ = ["SCRATCH_PREFIX", "CheckResult", "check_dump", "with_dbname"]
