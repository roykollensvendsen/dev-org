"""Backup and restore for the PostgreSQL durable store (A39).

Implements issue #131 (acceptance test A39): a backup of the durable store
restores the store, and the restore completes within the pilot's RPO/RTO
targets with measured evidence. The store's tables are devorg_*; a backup is
a PostgreSQL custom-format dump of them, and restore reproduces the full
state into a fresh database.

The service runs the database's own tools (pg_dump/pg_restore) against a
connection string, so it needs no knowledge of the store's schema beyond the
table names. Restore time is measured and returned so the pilot can state
RPO/RTO evidence instead of claiming it (A39).
"""

from __future__ import annotations

import shutil
import subprocess
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

import psycopg

if TYPE_CHECKING:
    from pathlib import Path

#: The store's tables, the same names PostgresStore creates.
STORE_TABLES = (
    "devorg_tasks",
    "devorg_attempts",
    "devorg_reservations",
    "devorg_wait_conditions",
    "devorg_events",
    "devorg_knowledge_records",
    "devorg_operations",
    "devorg_sessions",
)


class BackupError(RuntimeError):
    """A backup or restore failed; the message names the tool and its stderr."""


@dataclass
class RestoreResult:
    """The measured outcome of a restore (A39 evidence)."""

    restored: bool
    seconds: float
    detail: str


class BackupService:
    """Back up and restore the durable store with the database's own tools.

    ``pg_dump``/``pg_restore`` come from the same PostgreSQL installation the
    store runs against (the container in the dev workflow); a backup is a
    custom-format dump file, restore runs it into the target database.
    """

    def __init__(
        self,
        *,
        dump_bin: str | None = None,
        restore_bin: str | None = None,
        runner: list[str] | None = None,
    ) -> None:
        """Bind the service to the database tools (resolved on first use).

        ``runner`` is an optional command prefix (for example
        ``["docker", "exec", "devorg-pg-test"]``) so the dump and restore run
        with the *same* PostgreSQL version as the database. A version
        mismatch breaks restore: the host's newer pg_dump writes settings
        (``transaction_timeout``) that an older database does not know. With
        a docker runner the caller is responsible for moving the dump file
        into and out of the container (see the tests).
        """
        self._runner = list(runner or [])
        # With a runner (docker exec) the tool name resolves inside the
        # container, so use the bare name — an absolute host path would point
        # at the host's pg_dump inside the container (wrong or missing).
        if dump_bin is not None:
            self._dump_bin = dump_bin
        elif self._runner:
            self._dump_bin = "pg_dump"
        else:
            self._dump_bin = shutil.which("pg_dump") or ""
        if restore_bin is not None:
            self._restore_bin = restore_bin
        elif self._runner:
            self._restore_bin = "pg_restore"
        else:
            self._restore_bin = shutil.which("pg_restore") or ""

    def backup(self, *, dsn: str, path: Path) -> str:
        """Dump the store's tables to ``path``; return the dump's location.

        The custom format preserves types and order, so a restore reproduces
        the state exactly. When a runner (docker exec) is set, the dump runs
        with the database's own tools, avoiding version-mismatch settings.
        A failure names the tool's stderr (A39 needs a concrete reason, not
        silence).
        """
        if not self._dump_bin:
            msg = "pg_dump is not installed; a backup cannot run"
            raise BackupError(msg)
        # One --table per store table: pg_dump does not expand globs itself
        # and docker exec provides no shell, so a literal "devorg_*" would
        # fail. The names are the fixed store tables (not user input).
        table_args = [arg for table in STORE_TABLES for arg in ("--table", table)]
        command = [
            *self._runner,
            self._dump_bin,
            "--format=custom",
            "--no-owner",
            *table_args,
            "--dbname",
            dsn,
            "--file",
            str(path),
        ]
        done = subprocess.run(  # noqa: S603 - the database's own tool, our arguments
            command,
            capture_output=True,
            text=True,
            check=False,
        )
        if done.returncode != 0:
            msg = f"pg_dump failed: {done.stderr.strip()[-300:]}"
            raise BackupError(msg)
        return str(path)

    def restore(self, *, dsn: str, path: Path, wipe_tables: bool = True) -> RestoreResult:
        """Restore the dump into the database; measure the restore time.

        When ``wipe_tables`` is set (a fresh restore), the store's tables are
        emptied first so the restore starts from a clean state — the scenario
        A39 describes (recover after a loss). The elapsed restore time is
        measured and returned as the RPO/RTO evidence.
        """
        if not self._restore_bin:
            msg = "pg_restore is not installed; a restore cannot run"
            raise BackupError(msg)
        started = time.monotonic()
        self._restore(dsn=dsn, path=path, wipe_tables=wipe_tables)
        elapsed = time.monotonic() - started
        return RestoreResult(restored=True, seconds=round(elapsed, 3), detail=str(path))

    def _restore(self, *, dsn: str, path: Path, wipe_tables: bool) -> None:
        """Run the restore; dropping the tables first when requested.

        The restore recreates the tables from the dump, so the pre-restore
        state must be gone — dropping the store's tables is the true "after
        a loss" scenario (A39), and it avoids primary-key collisions with
        leftover schema.
        """
        if wipe_tables:
            _drop_tables(dsn)
        done = subprocess.run(  # noqa: S603 - the database's own tool, our arguments
            [
                *self._runner,
                self._restore_bin,
                "--no-owner",
                "--dbname",
                dsn,
                str(path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if done.returncode != 0:
            msg = f"pg_restore failed: {done.stderr.strip()[-300:]}"
            raise BackupError(msg)


def _wipe(dsn: str) -> None:
    """Empty every store table (used by tests to stage a clean state).

    Uses ``TRUNCATE``, not ``DELETE``: the event table is append-only at the
    storage layer (a DELETE trigger refuses any delete, issue #154), and
    TRUNCATE is the sanctioned path for a staged reset.
    """
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        # The table names are a fixed, private allowlist, not user input.
        cur.execute(f"TRUNCATE {', '.join(STORE_TABLES)} RESTART IDENTITY")


def _drop_tables(dsn: str) -> None:
    """Drop the store's tables so a restore recreates them from the dump."""
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        # The table names are a fixed, private allowlist, not user input.
        for table in STORE_TABLES:
            cur.execute(f"DROP TABLE IF EXISTS {table}")


__all__ = ["STORE_TABLES", "BackupError", "BackupService", "RestoreResult"]
