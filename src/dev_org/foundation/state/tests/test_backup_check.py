"""Backup check: prove the newest dump restores into a database of its own (ADR-DEV-046).

The night watch backs the durable store up each day and keeps seven dumps; a
backup counts only when a restore of it has been tried. ``BackupCheck`` makes
that try: it restores the newest dump into a fresh, disposable database on the
store's own server, reads back each store table's row count (what the dump
holds), and drops that database again — the real store is never written to.

The pure helpers (newest dump, dump age) and the check's shape are proven with
fakes, so they run anywhere. The full round-trip against a real database runs
only when a PostgreSQL server (a container in the dev workflow) is reachable,
exactly as ``src/dev_org/foundation/state/tests/test_backup.py`` does, and is skipped otherwise.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import _pg
import psycopg
import pytest
from psycopg import conninfo

from dev_org.entries.cli import cli_shell, durable_store
from dev_org.entries.commands import backup as backup_command
from dev_org.entries.commands.doctor.backup_note import backup_note
from dev_org.foundation.state import BackupService, CheckResult, PostgresStore
from dev_org.foundation.state.backup import STORE_TABLES, BackupError, RestoreResult, copy_row_counts
from dev_org.foundation.state.backup_check import MAX_DUMP_AGE_DAYS, BackupCheck
from dev_org.foundation.state.models import (
    Attempt,
    CiWaitCondition,
    Event,
    KnowledgeRecord,
    Reservation,
    Task,
)
from dev_org.service import settings

#: The container's name and its internal DSN, as in ``src/dev_org/state/tests/test_backup.py``.
CONTAINER = os.environ.get("DEVORG_PG_CONTAINER", "devorg-pg-test")
#: The fencing token the filled store's reservation carries.
FENCE = "fence-1"


def _container_dsn(pg_test_dsn: str) -> str:
    """The run's disposable DSN as the container sees it (its own localhost)."""
    params = conninfo.conninfo_to_dict(pg_test_dsn)
    params["host"] = "127.0.0.1"
    return conninfo.make_conninfo(**params)


# --------------------------------------------------------------------------
# The pure helpers, which need no database
# --------------------------------------------------------------------------


def test_newest_dump_returns_the_lexicographically_newest(tmp_path: Path) -> None:
    """The dump with the newest name wins; a later call can also get the top one."""
    directory = tmp_path / "backups"
    directory.mkdir()
    older = directory / "store-20261201-000000.dump"
    newer = directory / "store-20261202-000000.dump"
    older.write_bytes(b"a")
    newer.write_bytes(b"b")
    assert BackupCheck.newest_dump(directory) == newer


def test_newest_dump_returns_none_when_no_dump_exists(tmp_path: Path) -> None:
    """An empty (or missing) folder has no newest dump."""
    empty = tmp_path / "empty"
    empty.mkdir()
    assert BackupCheck.newest_dump(empty) is None
    assert BackupCheck.newest_dump(tmp_path / "missing") is None


def test_dump_age_days_measures_from_the_files_mtime(tmp_path: Path) -> None:
    """A dump written two days ago reports an age over the two-day bound."""
    dump = tmp_path / "store-20261201-000000.dump"
    dump.write_bytes(b"x")
    past = datetime.now(UTC) - timedelta(days=MAX_DUMP_AGE_DAYS, hours=1)
    os.utime(dump, (past.timestamp(), past.timestamp()))
    assert BackupCheck.dump_age_days(dump, datetime.now(UTC)) > MAX_DUMP_AGE_DAYS


# --------------------------------------------------------------------------
# The check's shape, driven with a fake restore service and stubbed helpers
# --------------------------------------------------------------------------


class _FakeRestore:
    """A stand-in for BackupService: a fixed restore and fixed rows in the dump."""

    def __init__(self, *, restored: bool, seconds: float = 0.5, held: int = 3) -> None:
        self._restored = restored
        self._seconds = seconds
        self._held = held
        self.restore_calls: list[dict[str, object]] = []

    def write_pgpass(self, *, dsn: str, path: Path) -> None:
        del dsn, path

    def dump_row_counts(self, path: Path) -> dict[str, int]:
        del path
        return dict.fromkeys(STORE_TABLES, self._held)

    def restore(self, *, dsn: str, path: Path, wipe_tables: bool, pgpass_file: str | None) -> RestoreResult:
        del pgpass_file
        self.restore_calls.append({"dsn": dsn, "wipe_tables": wipe_tables})
        if not self._restored:
            msg = "pg_restore refused the dump: the dump is empty or unreadable"
            raise BackupError(msg)
        return RestoreResult(restored=True, seconds=self._seconds, detail=str(path))


def _fresh_db(fresh: str) -> object:
    """A stub ``_create_disposable_dsn`` returning the named fresh database."""

    def _create(_source: str) -> str:
        return fresh

    return _create


def _count_each(count: int, missing: str | None = None) -> object:
    """A stub ``_row_counts`` giving every store table ``count`` rows (or one missing)."""

    def _count(_dsn: str) -> dict[str, int]:
        if missing is not None:
            return {table: count for table in STORE_TABLES if table != missing}
        return dict.fromkeys(STORE_TABLES, count)

    return _count


def test_check_restores_into_a_database_of_its_own_and_reads_back_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A good restore returns ok with every table's row count; the fresh db is dropped."""
    dump = tmp_path / "store-20261201-000000.dump"
    dump.write_bytes(b"custom-format dump bytes")
    fresh = "host=localhost dbname=devorg_backupcheck_1_abc user=postgres"
    fake = _FakeRestore(restored=True)
    monkeypatch.setattr("dev_org.foundation.state.backup_check._row_counts", _count_each(3))
    monkeypatch.setattr("dev_org.foundation.state.backup_check._create_disposable_dsn", _fresh_db(fresh))
    dropped: list[str] = []
    monkeypatch.setattr("dev_org.foundation.state.backup_check._drop_disposable_dsn", dropped.append)

    result = BackupCheck(service=fake).check(dsn="host=localhost dbname=devorg", path=dump)

    assert result.ok is True
    assert result.counts == dict.fromkeys(STORE_TABLES, 3)
    assert fake.restore_calls[0]["dsn"] == fresh  # restored into the disposable db
    assert fake.restore_calls[0]["wipe_tables"] is True
    assert dropped == [fresh]  # the disposable database is removed again


def test_check_reports_a_failed_restore_without_claiming_ok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A restore the service refuses is ok=False, names the reason, and drops the db."""
    dump = tmp_path / "store-20261201-000000.dump"
    dump.write_bytes(b"garbage")
    fresh = "host=localhost dbname=devorg_backupcheck_3_abc user=postgres"
    monkeypatch.setattr("dev_org.foundation.state.backup_check._create_disposable_dsn", _fresh_db(fresh))
    dropped: list[str] = []
    monkeypatch.setattr("dev_org.foundation.state.backup_check._drop_disposable_dsn", dropped.append)

    result = BackupCheck(service=_FakeRestore(restored=False)).check(
        dsn="host=localhost dbname=devorg", path=dump
    )

    assert result.ok is False
    assert result.seconds == 0.0
    assert "unreadable" in result.detail
    assert dropped == [fresh]


def test_check_fails_when_a_table_holds_fewer_rows_than_the_dump(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A restored table with fewer rows than the dump holds is a failed check."""
    dump = tmp_path / "store-20261201-000000.dump"
    dump.write_bytes(b"data")
    monkeypatch.setattr("dev_org.foundation.state.backup_check._row_counts", _count_each(2))
    monkeypatch.setattr(
        "dev_org.foundation.state.backup_check._create_disposable_dsn",
        _fresh_db("dbname=devorg_backupcheck_x"),
    )
    monkeypatch.setattr("dev_org.foundation.state.backup_check._drop_disposable_dsn", lambda _dsn: None)

    result = BackupCheck(service=_FakeRestore(restored=True, held=3)).check(dsn="dbname=devorg", path=dump)

    assert result.ok is False
    assert "devorg_tasks 2 of 3" in result.detail


def test_copy_row_counts_counts_the_rows_of_each_data_block() -> None:
    """The rows a dump holds are the lines between a COPY line and its end mark."""
    text = (
        "SET statement_timeout = 0;\n"
        "COPY public.devorg_tasks (id, body) FROM stdin;\n"
        "t-1\t{}\n"
        "t-2\t{\\n}\n"
        "\\.\n"
        "COPY public.devorg_events (id) FROM stdin;\n"
        "\\.\n"
    )
    assert copy_row_counts(text) == {"devorg_tasks": 2, "devorg_events": 0}


def test_check_fails_when_a_store_table_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A restored database missing a store table is a failed check, not a success."""
    dump = tmp_path / "store-20261201-000000.dump"
    dump.write_bytes(b"data")
    fake = _FakeRestore(restored=True)
    monkeypatch.setattr(
        "dev_org.foundation.state.backup_check._row_counts", _count_each(1, missing="devorg_events")
    )
    monkeypatch.setattr(
        "dev_org.foundation.state.backup_check._create_disposable_dsn",
        _fresh_db("host=localhost dbname=devorg_backupcheck_2_abc user=postgres"),
    )
    monkeypatch.setattr("dev_org.foundation.state.backup_check._drop_disposable_dsn", lambda _dsn: None)

    result = BackupCheck(service=fake).check(dsn="host=localhost dbname=devorg", path=dump)

    assert result.ok is False
    assert "devorg_events" in result.detail


# --------------------------------------------------------------------------
# The command: ``dev-org backup --check`` journals and exits (ADR-DEV-046)
# --------------------------------------------------------------------------


def _drive_command(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    result: CheckResult,
    age_days: float = 0.0,
    with_dump: bool = True,
) -> tuple[Path, Path]:
    """Run the command against a throwaway state/config folder; return (config, state).

    ``BackupCheck.check`` is stubbed to return ``result`` so no database is
    touched; the command's own plumbing (newest dump, dump age, journaling, the
    doctor state file, exit code) runs for real against the sandboxed folders.
    """
    state = tmp_path / "state"
    config = tmp_path / "config"
    config.mkdir(parents=True)
    dumps = state / "store-backups"
    dumps.mkdir(parents=True)
    if with_dump:
        dump = dumps / "store-20261201-000000.dump"
        dump.write_bytes(b"dump")
        past = datetime.now(UTC) - timedelta(days=age_days)
        os.utime(dump, (past.timestamp(), past.timestamp()))
    monkeypatch.setattr(backup_command.forms, "state_dir", lambda: state)
    monkeypatch.setattr(settings, "CONFIG_DIR", config)
    monkeypatch.setattr(backup_command, "hub_credentialed", lambda: True)
    monkeypatch.setattr(durable_store, "open_store", lambda **_: None)
    monkeypatch.setattr(backup_command, "require_hub_dsn", lambda: "host=localhost dbname=devorg")
    monkeypatch.setattr(BackupCheck, "check", lambda _self, **_kw: result)
    return config, state


def test_backup_check_command_succeeds_and_journals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A dump that restores exits 0, journals one store.backup_checked and records the state."""
    ok = CheckResult(
        dump="store-20261201-000000.dump",
        seconds=0.6,
        ok=True,
        counts=dict.fromkeys(STORE_TABLES, 1),
        detail="restored; every store table present",
    )
    config, state = _drive_command(monkeypatch, tmp_path, result=ok)

    exit_code = backup_command.backup(SimpleNamespace(check=True))

    assert exit_code == 0
    trace = config / "follow.jsonl"
    records = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines() if line]
    checked = [r for r in records if r.get("event_type") == backup_command.BACKUP_CHECKED_EVENT]
    assert len(checked) == 1
    assert checked[0]["payload"]["result"] == "ok"
    assert checked[0]["payload"]["seconds"] == 0.6
    stored = json.loads((state / "backup-check-last.json").read_text(encoding="utf-8"))
    assert stored["result"] == "ok"


def test_backup_check_command_fails_and_journals_only_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dump that fails to restore exits 1 and journals the failure, not a success."""
    failed = CheckResult(
        dump="store-20261201-000000.dump",
        seconds=0.0,
        ok=False,
        counts={},
        detail="the restore did not reproduce every store table",
    )
    config, _ = _drive_command(monkeypatch, tmp_path, result=failed)

    with pytest.raises(cli_shell.CliError) as raised:
        backup_command.backup(SimpleNamespace(check=True))
    assert raised.value.exit == 1

    trace = config / "follow.jsonl"
    records = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines() if line]
    checked = [r for r in records if r.get("event_type") == backup_command.BACKUP_CHECKED_EVENT]
    assert len(checked) == 1
    assert checked[0]["payload"]["result"] == "failed"


def test_backup_check_command_refuses_a_stale_dump(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A newest dump older than two days exits 1 as a stale backup (ADR-DEV-046)."""
    ok = CheckResult(dump="store-20261201-000000.dump", seconds=0.5, ok=True, counts={}, detail="restored")
    _drive_command(monkeypatch, tmp_path, result=ok, age_days=float(MAX_DUMP_AGE_DAYS) + 1.0)

    with pytest.raises(cli_shell.CliError) as raised:
        backup_command.backup(SimpleNamespace(check=True))
    assert raised.value.exit == 1
    assert "days old" in str(raised.value.why)


def test_backup_check_command_refuses_when_no_dump_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No dump at all is a failed check, not a silent pass (ADR-DEV-046)."""
    ok = CheckResult(dump="store-20261201-000000.dump", seconds=0.5, ok=True, counts={}, detail="restored")
    _drive_command(monkeypatch, tmp_path, result=ok, with_dump=False)

    with pytest.raises(cli_shell.CliError) as raised:
        backup_command.backup(SimpleNamespace(check=True))
    assert raised.value.exit == 1


def test_doctor_shows_a_failed_check_and_a_stale_dump(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After a failed check, and with a stale dump, doctor names the backup as a note."""
    failed = CheckResult(
        dump="store-20261201-000000.dump", seconds=0.0, ok=False, counts={}, detail="unreadable"
    )
    _, state = _drive_command(monkeypatch, tmp_path, result=failed)
    with pytest.raises(cli_shell.CliError):
        backup_command.backup(SimpleNamespace(check=True))
    note = backup_note()
    assert note is not None
    assert (note.name, note.state) == ("backup", "note")
    assert "failed: unreadable" in note.found
    past = (datetime.now(UTC) - timedelta(days=MAX_DUMP_AGE_DAYS + 1)).timestamp()
    os.utime(state / "store-backups" / "store-20261201-000000.dump", (past, past))
    stale = backup_note()
    assert stale is not None
    assert "days old" in stale.found


def test_doctor_is_quiet_about_a_backup_that_restores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recent dump whose last check passed adds no note, and no dump at all adds none."""
    ok = CheckResult(dump="store-20261201-000000.dump", seconds=0.4, ok=True, counts={}, detail="restored")
    _drive_command(monkeypatch, tmp_path, result=ok)
    assert backup_command.backup(SimpleNamespace(check=True)) == 0
    assert backup_note() is None


# --------------------------------------------------------------------------
# The full round-trip against a real disposable database (skipped without one)
# --------------------------------------------------------------------------


@pytest.fixture
def store(pg_test_dsn: str | None) -> PostgresStore:
    """A PostgresStore on the disposable database; tables empty."""
    if pg_test_dsn is None:
        pytest.skip("PostgreSQL is not reachable; skipping backup check evidence")
    try:
        conn = psycopg.connect(pg_test_dsn)
    except psycopg.Error, OSError:
        pytest.skip("PostgreSQL is not reachable; skipping backup check evidence")
    try:
        store = PostgresStore(conn)
        _pg.wipe(pg_test_dsn)
        yield store
    finally:
        conn.close()
        _pg.wipe(pg_test_dsn)


def _docker(*args: str) -> subprocess.CompletedProcess[str]:
    """Run a command inside the container; a missing container skips."""
    if shutil.which("docker") is None:
        pytest.skip("docker is not installed")
    done = subprocess.run(["docker", *args], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        pytest.skip(f"container {CONTAINER} is not reachable")
    return done


@pytest.fixture
def service(pg_test_dsn: str | None) -> BackupService:
    """A BackupService running the container's version-matched tools."""
    if pg_test_dsn is None:
        pytest.skip("PostgreSQL is not reachable; skipping backup check evidence")
    _docker("exec", CONTAINER, "pg_dump", "--version")  # skips when absent
    return BackupService(runner=["docker", "exec", CONTAINER])


def _fill_every_entity(store: PostgresStore) -> None:
    """Put one of each store entity in, so a restore must reproduce them all."""
    lease = datetime.now(UTC) + timedelta(minutes=5)
    store.save_task(
        Task(id="t-1", organization_id="o-1", project_id="p-1", external_id="GH-1", title="check me")
    )
    store.save_attempt(Attempt(id="a-1", task_id="t-1"))
    store.save_reservation(
        Reservation(
            id="r-1",
            attempt_id="a-1",
            worker_id="w",
            ownership_number=1,
            fencing_token=FENCE,
            lease_expires_at=lease,
        )
    )
    store.save_wait_condition(
        CiWaitCondition(
            id="c-1",
            task_id="t-1",
            repo="r",
            sha="abc",
            check_name="checks",
            next_action="wait",
        )
    )
    store.append_event(
        Event(
            id="ev-1",
            event_type="task.progress",
            organization_id="o-1",
            project_id="p-1",
            task_id="t-1",
            attempt_id="a-1",
            source="test",
        )
    )
    store.save_knowledge_record(
        KnowledgeRecord(
            id="k-1",
            scope="project",
            project_id="p-1",
            problem="p",
            approach="a",
            task_id="t-1",
            responsible="w-1",
        )
    )


def _container_scratch() -> str:
    """A fresh empty folder inside the container, made by the container's own mktemp."""
    return _docker("exec", CONTAINER, "mktemp", "-d").stdout.strip()


def _container_pgpass(service: BackupService, dsn: str) -> str:
    """Write a mode 600 .pgpass inside the container for ``dsn``; return its path."""
    entry = service.pgpass_entry(dsn)
    if not entry:
        return ""
    path = f"{_container_scratch()}/pgpass"
    entry_one = entry.rstrip("\n")
    _docker("exec", CONTAINER, "sh", "-c", f"printf '%s\\n' '{entry_one}' > {path} && chmod 600 {path}")
    return path


def test_check_restores_the_newest_dump_and_never_writes_to_the_real_store(
    store: PostgresStore, service: BackupService, pg_test_dsn: str
) -> None:
    """The check restores into a disposable db, counts rows, and leaves the store alone.

    The source store keeps every entity it was filled with (the check never
    writes to it), the check passes with every store table's rows read back, and
    the disposable database the check made is removed again.
    """
    _fill_every_entity(store)
    source_dsn = _container_dsn(pg_test_dsn)
    pgpass = _container_pgpass(service, source_dsn)

    # Take the dump the check will prove, into the container.
    container_dump = f"{_container_scratch()}/check.dump"
    service.backup(dsn=source_dsn, path=Path(container_dump), pgpass_file=pgpass)

    # The check restores into a database of its own and drops it again.
    check = BackupCheck(service=service)
    result = check.check(dsn=source_dsn, path=Path(container_dump), pgpass_path=None)

    assert result.ok is True
    assert result.counts["devorg_tasks"] == 1
    assert result.counts["devorg_events"] == 1
    # The real store was never written to: every entity is still there, and the
    # disposable database the check made is gone.
    assert store.get_task("t-1").title == "check me"  # type: ignore[union-attr]
    assert [e.id for e in store.events_for_task("t-1")] == ["ev-1"]
    names = [
        row[0] for row in psycopg.connect(pg_test_dsn).execute("SELECT datname FROM pg_database").fetchall()
    ]
    assert not any(name.startswith("devorg_backupcheck_") for name in names)
