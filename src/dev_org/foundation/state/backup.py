"""Backup and restore for the PostgreSQL durable store (A39).

Implements issue #131 (acceptance test A39): a backup of the durable store
restores the store, and the restore completes within the pilot's RPO/RTO
targets with measured evidence. The store's tables are devorg_*; a backup is
a PostgreSQL custom-format dump of them, and restore reproduces the full
state into a fresh database.

The service runs the database's own tools (pg_dump/pg_restore) against a
connection string, so it needs no knowledge of the store's schema beyond the
table names and the trigger functions, which a table dump leaves out and a
restore creates first so a newly made, empty database takes the dump. Restore
time is measured and returned so the pilot can state RPO/RTO evidence instead
of claiming it (A39).

A restore first verifies the dump with ``pg_restore --list`` and refuses,
dropping nothing, when the dump is empty or unreadable (t-GH-276): a restore
must never wipe the surviving tables on behalf of a bad archive. The
database password is kept off the tool command line: it is redacted from the
connection string and carried in a mode 600 password file named by
``PGPASSFILE``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

import psycopg
from psycopg import conninfo

from dev_org.foundation.state.pg import pg_backlog, pg_store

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
    "devorg_dependency_edges",
    "devorg_backlog_tasks",
    "devorg_backlog_changes",
    "devorg_schema_version",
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

    def backup(self, *, dsn: str, path: Path, pgpass_file: str | None = None) -> str:
        """Dump the store's tables to ``path``; return the dump's location.

        The custom format preserves types and order, so a restore reproduces
        the state exactly. When a runner (docker exec) is set, the dump runs
        with the database's own tools, avoiding version-mismatch settings.
        A failure names the tool's stderr (A39 needs a concrete reason, not
        silence). ``pgpass_file`` is a mode 600 password file (a ``.pgpass``
        entry written by the caller, or by :meth:`write_pgpass`) the tool reads
        through ``PGPASSFILE``; without one it reads ``PGPASSWORD``. Either way
        the password never appears on the command line (LOG-R30).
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
            _dsn_without_password(dsn),
            "--file",
            str(path),
        ]
        secret = _secret_env(dsn, pgpass_file)
        done = _run(_command(command, self._runner, secret), secret)
        if done.returncode != 0:
            msg = f"pg_dump failed: {done.stderr.strip()[-300:]}"
            raise BackupError(msg)
        return str(path)

    def restore(
        self,
        *,
        dsn: str,
        path: Path,
        wipe_tables: bool = True,
        pgpass_file: str | None = None,
    ) -> RestoreResult:
        """Restore the dump into the database; measure the restore time.

        The dump is first verified with ``pg_restore --list``; when it is
        empty or unreadable the restore is refused and nothing is dropped
        (t-GH-276), so a bad archive never wipes the surviving tables. When
        ``wipe_tables`` is set (a fresh restore), the store's tables are
        emptied first so the restore starts from a clean state — the scenario
        A39 describes (recover after a loss). The elapsed restore time is
        measured and returned as the RPO/RTO evidence. ``pgpass_file`` works
        exactly as in :meth:`backup`.
        """
        if not self._restore_bin:
            msg = "pg_restore is not installed; a restore cannot run"
            raise BackupError(msg)
        self._verify_dump(path=path, pgpass_file=pgpass_file)
        started = time.monotonic()
        self._restore(dsn=dsn, path=path, wipe_tables=wipe_tables, pgpass_file=pgpass_file)
        elapsed = time.monotonic() - started
        return RestoreResult(restored=True, seconds=round(elapsed, 3), detail=str(path))

    def _verify_dump(self, *, path: Path, pgpass_file: str | None) -> None:
        """Refuse a restore when the dump is empty or unreadable (t-GH-276).

        ``pg_restore --list`` prints the archive's object listing and fails
        on a truncated or unreadable custom-format archive; an empty dump
        yields nothing even on success. Either way the archive cannot be
        restored, and the verification runs *before* any table is dropped so
        the surviving data is never wiped for a dump that would then fail.
        """
        secret = _secret_env("", pgpass_file)
        done = _run(
            _command([*self._runner, self._restore_bin, "--list", str(path)], self._runner, secret),
            secret,
        )
        listing = done.stdout.strip() if done.returncode == 0 else ""
        if done.returncode != 0 or not listing:
            reason = done.stderr.strip()[-300:] or "the dump is empty or unreadable"
            msg = f"pg_restore refused the dump: {reason}"
            raise BackupError(msg)

    def _restore(
        self,
        *,
        dsn: str,
        path: Path,
        wipe_tables: bool,
        pgpass_file: str | None,
    ) -> None:
        """Run the restore; dropping the tables first when requested.

        The restore recreates the tables from the dump, so the pre-restore
        state must be gone — dropping the store's tables is the true "after
        a loss" scenario (A39), and it avoids primary-key collisions with
        leftover schema. The dump has already been verified, so a drop here
        is never wasted on a bad archive (t-GH-276).
        """
        if wipe_tables:
            _drop_tables(dsn)
        _create_guard_functions(dsn)
        restore = [
            *self._runner,
            self._restore_bin,
            "--no-owner",
            "--dbname",
            _dsn_without_password(dsn),
            str(path),
        ]
        secret = _secret_env(dsn, pgpass_file)
        done = _run(_command(restore, self._runner, secret), secret)
        if done.returncode != 0:
            msg = f"pg_restore failed: {done.stderr.strip()[-300:]}"
            raise BackupError(msg)

    def dump_row_counts(self, path: Path) -> dict[str, int]:
        """How many rows the dump holds for each table, read from the file alone.

        ``pg_restore --data-only --file -`` prints the dump's data as SQL with
        no database: each table is a ``COPY`` block with one line per row, ended
        by a line holding a backslash and a dot. A table the dump holds no data block for is
        left out. Raises :class:`BackupError` when the dump cannot be read.
        """
        if not self._restore_bin:
            msg = "pg_restore is not installed; the dump cannot be read"
            raise BackupError(msg)
        command = [*self._runner, self._restore_bin, "--data-only", "--file", "-", str(path)]
        done = _run(command, {})
        if done.returncode != 0:
            msg = f"pg_restore could not read the dump: {done.stderr.strip()[-300:]}"
            raise BackupError(msg)
        return copy_row_counts(done.stdout)

    @staticmethod
    def pgpass_entry(dsn: str) -> str:
        """The ``.pgpass`` line that authenticates ``dsn``, or an empty string.

        Written by :meth:`write_pgpass` and by callers so the password never
        passes on a command line. When the connection string names no
        password the line is empty, so a caller can skip the file entirely.
        """
        params = conninfo.conninfo_to_dict(dsn)
        password = params.get("password")
        if not password:
            return ""
        host = params.get("host") or "*"
        port = params.get("port") or "*"
        dbname = params.get("dbname") or "*"
        user = params.get("user") or "*"
        return f"{host}:{port}:{dbname}:{user}:{password}\n"

    def write_pgpass(self, *, dsn: str, path: Path) -> str | None:
        """Write the ``.pgpass`` entry for ``dsn`` to ``path`` (mode 600).

        Returns the written path, or None when the connection string carries
        no password (there is nothing to protect). ``path`` must live where
        the dump/restore tool reads it from — the host for a local run, or
        inside the container that a runner drives. The mode is forced to 600
        so only the owning user can read the credential, which is the point
        of the password file (t-GH-276).
        """
        entry = self.pgpass_entry(dsn)
        if not entry:
            return None
        path.write_text(entry, encoding="utf-8")
        path.chmod(0o600)
        return str(path)


def _dsn_without_password(dsn: str) -> str:
    """The command-line connection string, its password always dropped (LOG-R30).

    A command line is visible to every user of the machine, so the tool reads
    the password from its environment instead (:func:`_secret_env`).
    """
    params = conninfo.conninfo_to_dict(dsn)
    params.pop("password", None)
    kept = cast("dict[str, str]", {key: value for key, value in params.items() if value is not None})
    return conninfo.make_conninfo(**kept)


def _secret_env(dsn: str, pgpass_file: str | None) -> dict[str, str]:
    """Where the tool finds the password: the password file, else ``PGPASSWORD``."""
    if pgpass_file is not None:
        return {"PGPASSFILE": pgpass_file}
    password = conninfo.conninfo_to_dict(dsn).get("password") if dsn else None
    return {"PGPASSWORD": str(password)} if password else {}


def copy_row_counts(sql: str) -> dict[str, int]:
    """The rows in each ``COPY ... FROM stdin`` block of a data-only SQL text.

    The table is the last dotted part of the name after ``COPY``, so
    ``COPY public.devorg_tasks (id, ...)`` counts under ``devorg_tasks``. The
    text format writes one line per row and escapes a newline inside a value.
    """
    counts: dict[str, int] = {}
    table: str | None = None
    for line in sql.splitlines():
        if table is None:
            table = _copy_table(line)
            if table is not None:
                counts[table] = 0
        elif line == "\\.":
            table = None
        else:
            counts[table] += 1
    return counts


def _copy_table(line: str) -> str | None:
    """The table a ``COPY ... FROM stdin;`` line starts, or None for any other line."""
    if not (line.startswith("COPY ") and line.endswith("FROM stdin;")):
        return None
    name = line.split()[1]
    return name.rsplit(".", 1)[-1].strip('"')


def _run(command: list[str], secret: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run one of the database's own tools, ``secret`` in its environment only."""
    return subprocess.run(  # noqa: S603 - the database's own tool, our arguments
        command,
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, **secret},
    )


def _command(command: list[str], runner: list[str], secret: dict[str, str]) -> list[str]:
    """The final command: a runner (docker exec) also passes the secret on.

    A bare host command reads ``secret`` from its environment; a docker exec
    runner does not hand it on, so each is named in a ``-e`` option before the
    container name. The password file's path is written out, but the password
    is named alone, and docker reads its value from its own environment.
    """
    if not (runner and secret):
        return command
    options = [part for name in secret for part in ("-e", _runner_option(name, secret[name]))]
    return [*runner[:-1], *options, runner[-1], *command[len(runner) :]]


def _runner_option(name: str, value: str) -> str:
    """One ``-e`` value: ``NAME=value`` for a path, the bare name for the password."""
    return name if name == "PGPASSWORD" else f"{name}={value}"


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


def _create_guard_functions(dsn: str) -> None:
    """Create the functions the dump's triggers call, so an empty database can take it.

    A dump of the store's tables holds their triggers but not the functions
    those triggers run. A newly made database has neither, so the restore
    would fail on the first trigger (issue #6926). Each statement is safe to
    repeat on a database that already has the function.
    """
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        for statement in (pg_store.EVENTS_GUARD_FUNCTION, pg_backlog.GUARD_FUNCTION):
            cur.execute(statement)


__all__ = ["STORE_TABLES", "BackupError", "BackupService", "RestoreResult"]
