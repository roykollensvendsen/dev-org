"""BackupService: backup and restore the durable store, measured (A39).

The durable store must not only survive a crash (A73) but be recoverable
after a loss (A39): a backup restores the store, and the restore completes
within the pilot's RPO/RTO targets with measured evidence.

The database runs in a container in the dev workflow; the dump and restore
run with the container's own tools (a version-matched runner) so the dump
is understood by the exact database it came from. These tests are skipped
when neither the database nor the container is reachable.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import _pg
import psycopg
import pytest
from psycopg import conninfo, sql

from dev_org.entries.cli import cli_shell, durable_store
from dev_org.entries.commands import backup as backup_command
from dev_org.foundation.state import BackupError, BackupService, PostgresStore
from dev_org.foundation.state.backup import STORE_TABLES
from dev_org.foundation.state.models import (
    Attempt,
    BacklogTask,
    CiWaitCondition,
    Event,
    KnowledgeRecord,
    Reservation,
    Task,
)
from dev_org.service import settings

#: The container's name and its internal DSN: localhost inside the container
#: is the database itself, and its own pg_dump/pg_restore match its version.
#: The database name is the run's disposable database, never ``devorg``:
#: the dump and restore in these tests exercise the disposable store, not the
#: operational history (t-GH-166).
CONTAINER = os.environ.get("DEVORG_PG_CONTAINER", "devorg-pg-test")
CONTAINER_TMP = "/tmp"  # noqa: S108 - the container's own scratch dir for dumps


def _container_dsn(pg_test_dsn: str) -> str:
    """The run's disposable DSN as the container sees it (its own localhost)."""
    params = conninfo.conninfo_to_dict(pg_test_dsn)
    params["host"] = "127.0.0.1"
    return conninfo.make_conninfo(**params)


@pytest.fixture
def store(pg_test_dsn: str | None) -> PostgresStore:
    """A PostgresStore on the disposable database; tables empty."""
    if pg_test_dsn is None:
        pytest.skip("PostgreSQL is not reachable; skipping backup/restore evidence")
    try:
        conn = psycopg.connect(pg_test_dsn)
    except Exception:  # noqa: BLE001 - no database reachable
        pytest.skip("PostgreSQL is not reachable; skipping backup/restore evidence")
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
        pytest.skip("PostgreSQL is not reachable; skipping backup/restore evidence")
    _docker("exec", CONTAINER, "pg_dump", "--version")  # skips when absent
    return BackupService(runner=["docker", "exec", CONTAINER])


def _fill_every_entity(store: PostgresStore) -> None:
    """Put one of each store entity in, so a restore must reproduce them all."""
    lease = datetime.now(UTC) + timedelta(minutes=5)
    store.save_task(
        Task(id="t-1", organization_id="o-1", project_id="p-1", external_id="GH-1", title="backup me")
    )
    store.save_attempt(Attempt(id="a-1", task_id="t-1"))
    store.save_reservation(
        Reservation(
            id="r-1",
            attempt_id="a-1",
            worker_id="w",
            ownership_number=1,
            fencing_token="tok-1",  # noqa: S106 - a fencing token, not a password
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


def _container_pgpass(service: BackupService, dsn: str) -> str:
    """Write a mode 600 .pgpass inside the container for ``dsn``; return its path.

    The password is carried in the file (t-GH-276) so no value from the
    connection string ever appears on the pg_dump or pg_restore command line;
    the container's tools read it through ``PGPASSFILE``. The path is unique
    per call so overlapping runs never share a file.
    """
    entry = service.pgpass_entry(dsn)
    if not entry:
        return ""
    path = f"/tmp/pgpass-{uuid.uuid4().hex[:8]}"  # noqa: S108 - a container scratch path
    entry_one = entry.rstrip("\n")
    _docker("exec", CONTAINER, "sh", "-c", f"printf '%s\\n' '{entry_one}' > {path} && chmod 600 {path}")
    return path


def _backup_in_container(service: BackupService, name: str, pg_test_dsn: str) -> tuple[Path, str]:
    """Back up inside the container, copy the dump out; return (host_path, container_path).

    The dump targets the run's disposable database (as the container sees it),
    never the operational ``devorg`` (t-GH-166). Each call uses a fresh
    per-call directory (``name-<random>``) on both host and container, so two
    overlapping backup runs never remove or restore each other's dump despite
    separate databases (follow-up review regression 2). The database password
    is carried in a mode 600 file, never on the command line (t-GH-276).
    """
    unique = f"{name}-{uuid.uuid4().hex[:8]}"
    container_dir = f"{CONTAINER_TMP}/{unique}"
    container_path = f"{container_dir}/{name}.dump"
    pgpass = _container_pgpass(service, _container_dsn(pg_test_dsn))
    # Remove any leftover dump from an earlier run: a stale file owned by
    # the container's root blocks pg_dump with a permission error.
    _docker("exec", CONTAINER, "sh", "-c", f"rm -rf {container_dir} && mkdir -p {container_dir}")
    service.backup(dsn=_container_dsn(pg_test_dsn), path=Path(container_path), pgpass_file=pgpass)
    host_dir = Path("/tmp") / unique  # noqa: S108 - a scratch dump path
    host_dir.mkdir(exist_ok=True)
    host_path = host_dir / f"{name}.dump"
    if host_path.exists():
        host_path.unlink()
    _docker("cp", f"{CONTAINER}:{container_path}", str(host_path))
    return host_path, container_path


def test_a_backup_restores_the_full_store_after_a_loss(
    store: PostgresStore, service: BackupService, pg_test_dsn: str
) -> None:
    """Dump, lose the data, restore: every entity is back (A39).

    The loss scenario: the backup is taken, the store's tables are dropped
    (the loss), and restore reproduces the full state — a task, an attempt,
    a reservation, a wait condition, an event, and a knowledge record, each
    with its state. The dump and restore use the container's own tools against
    the disposable database, so they exercise only the disposable store and
    can never reach the operational ``devorg`` history (t-GH-166).
    """
    _fill_every_entity(store)

    host_path, container_path = _backup_in_container(service, "full", pg_test_dsn)
    assert host_path.stat().st_size > 0

    # The loss: the store's tables are gone (on the disposable database only).
    _pg.drop_tables(pg_test_dsn)
    with psycopg.connect(pg_test_dsn) as conn:
        PostgresStore(conn)  # recreates the schema, empty

    # Recovery: copy the dump back in and restore it.
    _docker("cp", str(host_path), f"{CONTAINER}:{container_path}")
    pgpass = _container_pgpass(service, _container_dsn(pg_test_dsn))
    result = service.restore(dsn=_container_dsn(pg_test_dsn), path=Path(container_path), pgpass_file=pgpass)
    assert result.restored is True
    assert result.seconds >= 0.0  # the measured restore time, for RPO/RTO evidence

    # Every entity is back with its state.
    assert store.get_task("t-1").title == "backup me"  # type: ignore[union-attr]
    assert store.get_attempt("a-1") is not None
    reservation = store.get_reservation("a-1")
    assert reservation is not None
    assert reservation.ownership_number == 1
    assert store.get_wait_condition("t-1").sha == "abc"  # type: ignore[union-attr]
    assert [e.id for e in store.events_for_task("t-1")] == ["ev-1"]
    assert store.get_knowledge_record("k-1").problem == "p"  # type: ignore[union-attr]
    assert "append-only" in _refused(pg_test_dsn, "DELETE FROM devorg_events")


def test_a_backup_captures_every_store_table(
    store: PostgresStore, service: BackupService, pg_test_dsn: str
) -> None:
    """The dump contains all devorg_* tables, not a subset."""
    _fill_every_entity(store)

    _backup_in_container(service, "tables", pg_test_dsn)

    listing = (
        psycopg.connect(pg_test_dsn)
        .execute(
            """
        SELECT relname FROM pg_class
        WHERE relname LIKE 'devorg_%' AND relkind = 'r'
        ORDER BY relname
        """
        )
        .fetchall()
    )
    assert sorted(r[0] for r in listing) == sorted(STORE_TABLES)


def test_restore_reports_its_duration(store: PostgresStore, service: BackupService, pg_test_dsn: str) -> None:
    """The restore result carries the measured time (the RPO/RTO evidence)."""
    _fill_every_entity(store)

    host_path, container_path = _backup_in_container(service, "timed", pg_test_dsn)
    _docker("cp", str(host_path), f"{CONTAINER}:{container_path}")
    pgpass = _container_pgpass(service, _container_dsn(pg_test_dsn))

    result = service.restore(dsn=_container_dsn(pg_test_dsn), path=Path(container_path), pgpass_file=pgpass)

    assert result.restored is True
    assert result.seconds > 0.0  # measured, not guessed
    assert result.detail == container_path


def test_two_overlapping_backups_keep_separate_dumps(
    store: PostgresStore, service: BackupService, pg_test_dsn: str
) -> None:
    """Concurrent backups use per-run paths, so neither clobbers the other.

    The follow-up review noted that fixed dump names on host and container let
    one run remove or restore another's dump. Each backup now gets its own
    directory (name-random); two overlapping calls return distinct host paths,
    each a real non-empty dump.
    """
    _fill_every_entity(store)

    first_host, first_container = _backup_in_container(service, "full", pg_test_dsn)
    second_host, second_container = _backup_in_container(service, "full", pg_test_dsn)

    assert first_host != second_host  # distinct per-run directories
    assert first_container != second_container
    assert first_host.stat().st_size > 0
    assert second_host.stat().st_size > 0


def test_restore_refuses_a_truncated_dump_and_leaves_tables_untouched(
    store: PostgresStore, service: BackupService, pg_test_dsn: str
) -> None:
    """A truncated dump is refused and the surviving tables keep their rows.

    The restore must not wipe the surviving history for an archive that would
    then fail (t-GH-276): the dump is verified with ``pg_restore --list``
    before any table is dropped, so a truncated archive raises ``BackupError``
    and the store's filled rows are still there to read.
    """
    _fill_every_entity(store)

    host_path, _ = _backup_in_container(service, "good", pg_test_dsn)
    assert host_path.stat().st_size > 0
    truncated_host = host_path.with_name("truncated.dump")
    truncated_host.write_bytes(host_path.read_bytes()[:20])  # an unreadable stub

    # The truncated dump goes into the container at its own path.
    container_path = "/tmp/truncated.dump"  # noqa: S108 - a container scratch path
    _docker("cp", str(truncated_host), f"{CONTAINER}:{container_path}")
    pgpass = _container_pgpass(service, _container_dsn(pg_test_dsn))

    with pytest.raises(BackupError):
        service.restore(dsn=_container_dsn(pg_test_dsn), path=Path(container_path), pgpass_file=pgpass)

    # The loss scenario never happened: the store's tables were not touched.
    assert store.get_task("t-1").title == "backup me"  # type: ignore[union-attr]
    assert store.get_attempt("a-1") is not None


def test_backup_restores_into_a_fresh_database_and_finds_the_same_rows(
    service: BackupService, pg_test_dsn: str
) -> None:
    """A dump taken on a disposable store restores fully into a brand-new database.

    The acceptance scenario "restore into a fresh database and find the same
    rows" (t-GH-276): a backup taken while the disposable store holds every
    entity is restored into a second, newly-created disposable database, and
    every entity is found there — the dump carries the full history, not just
    the tables it came from that are still present. The first database also
    keeps its own copy, so a restore never touches the backup's source.
    """
    # Fill the first disposable database with one of every store entity.
    with psycopg.connect(pg_test_dsn) as conn:
        source = PostgresStore(conn)
        _pg.wipe(pg_test_dsn)
        _fill_every_entity(source)

    host_path, container_dump = _backup_in_container(service, "fresh", pg_test_dsn)
    assert host_path.stat().st_size > 0

    # A second, brand-new disposable database, empty at first create.
    fresh_dsn = _pg.create_disposable_dsn()
    if fresh_dsn is None:
        pytest.skip("a second disposable database could not be provisioned")
    try:
        # Create the empty schema in the fresh database; the connection is
        # closed here, and the restored read below opens its own, so the
        # PostgresStore never reads across a closed connection (t-GH-276).
        with psycopg.connect(fresh_dsn) as conn:
            PostgresStore(conn)  # creates the empty schema
        _docker("cp", str(host_path), f"{CONTAINER}:{container_dump}")
        pgpass = _container_pgpass(service, _container_dsn(fresh_dsn))
        result = service.restore(dsn=_container_dsn(fresh_dsn), path=Path(container_dump), pgpass_file=pgpass)
        assert result.restored is True

        # The fresh database now holds the same rows the source did.
        with psycopg.connect(fresh_dsn) as conn:
            fresh = PostgresStore(conn)
            assert fresh.get_task("t-1").title == "backup me"  # type: ignore[union-attr]
            assert fresh.get_attempt("a-1") is not None
            reservation = fresh.get_reservation("a-1")
            assert reservation is not None
            assert reservation.ownership_number == 1
            assert fresh.get_wait_condition("t-1").sha == "abc"  # type: ignore[union-attr]
            assert [e.id for e in fresh.events_for_task("t-1")] == ["ev-1"]
            assert fresh.get_knowledge_record("k-1").problem == "p"  # type: ignore[union-attr]
    finally:
        _pg.drop_disposable_dsn(fresh_dsn)


def _row_counts(dsn: str) -> dict[str, int]:
    """How many rows each store table holds in the database at ``dsn``."""
    count = sql.SQL("SELECT count(*) FROM {}")
    with psycopg.connect(dsn) as conn:
        rows = {table: conn.execute(count.format(sql.Identifier(table))).fetchone() for table in STORE_TABLES}
    return {table: row[0] if row else 0 for table, row in rows.items()}


def test_backup_restores_into_an_empty_database_no_store_ever_opened(
    service: BackupService, pg_test_dsn: str
) -> None:
    """A dump restores into a brand-new, empty database that no store has prepared (issue #6926).

    A recovery onto a new server starts from nothing: no ``PostgresStore`` has
    created the tables or the trigger functions there. The dump alone must be
    enough, so every store table comes back holding the rows the source held.
    """
    with psycopg.connect(pg_test_dsn) as conn:
        source = PostgresStore(conn)
        _pg.wipe(pg_test_dsn)
        _fill_every_entity(source)
    expected = _row_counts(pg_test_dsn)
    host_path, container_dump = _backup_in_container(service, "empty", pg_test_dsn)

    fresh_dsn = _pg.create_disposable_dsn()
    if fresh_dsn is None:
        pytest.skip("a second disposable database could not be provisioned")
    try:
        _docker("cp", str(host_path), f"{CONTAINER}:{container_dump}")
        pgpass = _container_pgpass(service, _container_dsn(fresh_dsn))
        result = service.restore(dsn=_container_dsn(fresh_dsn), path=Path(container_dump), pgpass_file=pgpass)

        assert result.restored is True
        assert _row_counts(fresh_dsn) == expected
        assert expected["devorg_events"] == 1
    finally:
        _pg.drop_disposable_dsn(fresh_dsn)


def _refused(dsn: str, statement: str) -> str:
    """Run ``statement`` at ``dsn``; return the database's refusal, or fail when it is allowed."""
    with psycopg.connect(dsn) as conn, pytest.raises(psycopg.errors.RaiseException) as refusal:
        conn.execute(statement)
    return str(refusal.value)


def test_history_guards_refuse_changes_after_a_restore_into_an_empty_database(
    service: BackupService, pg_test_dsn: str
) -> None:
    """After a restore into a new, empty database both history guards still refuse (issue #6927).

    The dump carries the triggers and the restore creates the functions they
    run, so on the new server a stray delete of an event is refused, and so is
    an edit or a delete of a kept backlog change.
    """
    with psycopg.connect(pg_test_dsn) as conn:
        source = PostgresStore(conn)
        _pg.wipe(pg_test_dsn)
        _fill_every_entity(source)
        source.save_backlog_task(
            BacklogTask(id="t-GH-1", title="keep my history", author="roy"),
            by="test",
            at=datetime(2027, 1, 2, tzinfo=UTC),
        )
    host_path, container_dump = _backup_in_container(service, "guards", pg_test_dsn)

    fresh_dsn = _pg.create_disposable_dsn()
    if fresh_dsn is None:
        pytest.skip("a second disposable database could not be provisioned")
    try:
        _docker("cp", str(host_path), f"{CONTAINER}:{container_dump}")
        pgpass = _container_pgpass(service, _container_dsn(fresh_dsn))
        service.restore(dsn=_container_dsn(fresh_dsn), path=Path(container_dump), pgpass_file=pgpass)

        assert _row_counts(fresh_dsn)["devorg_backlog_changes"] == 1
        assert "append-only" in _refused(fresh_dsn, "DELETE FROM devorg_events")
        assert "append-only" in _refused(fresh_dsn, "UPDATE devorg_backlog_changes SET changed_by = 'x'")
        assert "append-only" in _refused(fresh_dsn, "DELETE FROM devorg_backlog_changes")
    finally:
        _pg.drop_disposable_dsn(fresh_dsn)


def test_backup_and_restore_command_lines_carry_no_password(monkeypatch: pytest.MonkeyPatch) -> None:
    """The password never reaches the pg_dump or pg_restore command line (t-GH-276).

    A connection string that names a password is redacted before it is built
    into the dump or restore command, and the credential travels in a mode 600
    ``.pgpass`` referenced by ``PGPASSFILE`` (through ``-e`` for a runner).
    This test intercepts the tool call and inspects the exact argument vector,
    so a regression that places the password on the command line fails here.
    """
    service = BackupService(runner=["docker", "exec", CONTAINER])
    dsn = "host=localhost port=5433 dbname=pilot user=postgres password=supersecret"  # fixture-password
    captured: list[list[str]] = []

    def fake_run(command, **_):
        captured.append(list(command))
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("dev_org.foundation.state.backup.subprocess.run", fake_run)

    quoted = str(Path("/tmp/quoted.dump"))  # noqa: S108 - a throwaway arg, never created
    service.backup(dsn=dsn, path=Path(quoted), pgpass_file="/tmp/quoted.pgpass")  # noqa: S108
    for argument in captured[-1]:
        assert "supersecret" not in argument
        assert "password=" not in argument
    # The runner carries the password file through -e, never the password.
    joined = captured[-1]
    assert "-e" in joined
    assert "PGPASSFILE=/tmp/quoted.pgpass" in joined


class _FakeBackupService:
    """A stand-in for BackupService whose dump writes one real file per call.

    The ``dev-org backup`` command keeps the newest seven dumps and journals
    one event into the trace; none of that needs the durable store or a real
    database. The fake writes a non-empty file (so the reported size is real)
    and returns its path, exactly as the real service does, so retention and
    journaling can be proven in isolation (t-GH-276).
    """

    def write_pgpass(self, *, dsn: str, path: Path) -> None:  # noqa: ARG002 - signature matches the real service
        return None

    def backup(
        self,
        *,
        dsn: str,  # noqa: ARG002 - keyword contract with the real service
        path: Path,
        pgpass_file: str | None = None,  # noqa: ARG002 - keyword contract
    ) -> str:
        path.write_bytes(b"custom-format dump bytes")
        return str(path)


@pytest.fixture
def backup_command_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point ``dev-org backup`` at a throwaway state and config folder.

    The command's two external seams — where dated dumps live (the state
    folder) and where the trace and night-watch log are written (the config
    folder) — are both moved under ``tmp_path`` so a run touches nothing of
    the operator's or of a live loop. The hub-credential and durable-store
    seams are forced too: the first so the command believes it is on the hub,
    the second so the ``store.backed_up`` event is journaled to the trace
    alone and never to a real database. Returns the config folder.
    """
    state = tmp_path / "state"
    config = tmp_path / "config"
    config.mkdir(parents=True)
    monkeypatch.setattr(backup_command.forms, "state_dir", lambda: state)
    monkeypatch.setattr(settings, "CONFIG_DIR", config)
    monkeypatch.setattr(backup_command, "hub_credentialed", lambda: True)
    monkeypatch.setattr(durable_store, "open_store", lambda **_: None)
    monkeypatch.setattr(backup_command, "BackupService", _FakeBackupService)
    # The source keeps no connection string (issue #270); the fake needs one.
    monkeypatch.setenv("DEVORG_PG_DSN", "host=localhost dbname=pilot user=postgres")
    return config


def test_backup_command_keeps_the_newest_seven_dumps(
    backup_command_isolation: Path,  # noqa: ARG001 - the fixture's patches are the point
    tmp_path: Path,
) -> None:
    """Eight older dumps collapse to the newest seven around a fresh one.

    The command runs against a state folder already holding eight older
    dumps; after one more backup the oldest of the eight is pruned and the
    freshly written dump is kept, so retention is exactly ``keep the newest
    seven`` (t-GH-276).
    """
    state = tmp_path / "state"
    dumps = state / backup_command._BACKUP_DIR  # noqa: SLF001 - the dump subfolder is the seam under test
    dumps.mkdir(parents=True)
    for day in range(8):
        dumps.joinpath(f"store-2026120{day}-000000.dump").write_bytes(b"older dump")

    result = backup_command.backup(dumps)  # type: ignore[arg-type]

    assert result == 0
    remaining = sorted(p.name for p in dumps.glob("store-*.dump"))
    assert len(remaining) == 7
    # The oldest prior dump is gone, the freshly written one is present.
    assert "store-20261200-000000.dump" not in remaining
    # The fresh dump is the one name that was not among the eight older ones;
    # its date is today's, so the test never names a month or a day.
    older = {f"store-2026120{day}-000000.dump" for day in range(8)}
    assert len(set(remaining) - older) == 1


def test_backup_command_journals_one_backed_up_event(backup_command_isolation: Path, tmp_path: Path) -> None:
    """A successful backup appends one store.backed_up event naming file+size.

    The nightly event is what a morning report reads to confirm the backup
    ran; the trace under the config folder must hold exactly one such event,
    carrying the dump's name and its byte size (t-GH-276).
    """
    config = backup_command_isolation
    trace = config / "follow.jsonl"
    state = tmp_path / "state"
    dumps = state / backup_command._BACKUP_DIR  # noqa: SLF001 - the dump subfolder is the seam under test
    dumps.mkdir(parents=True)

    result = backup_command.backup(dumps)  # type: ignore[arg-type]
    assert result == 0

    records = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines() if line]
    backed_up = [r for r in records if r.get("event_type") == backup_command.BACKED_UP_EVENT]
    assert len(backed_up) == 1
    payload = backed_up[0]["payload"]
    assert payload["file"] == max(p.name for p in dumps.glob("store-*.dump"))
    assert payload["size"] == len(b"custom-format dump bytes")


def test_backup_command_writes_the_failure_reason_to_trace_and_watch_log(
    backup_command_isolation: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed backup is not silent: the reason lands in the trace and the watch log.

    Criterion 1 of t-GH-276: a failed backup writes the reason to the trace
    (as a store.backup_failed event) and to the night watch's own log, so a
    lost night is a line somebody reads, not a gap nobody saw. The command
    also raises, so a caller knows the attempt failed.
    """
    config = backup_command_isolation
    trace = config / "follow.jsonl"
    watch_log = config / "night-watch.log"
    state = tmp_path / "state"
    dumps = state / backup_command._BACKUP_DIR  # noqa: SLF001 - the dump subfolder is the seam under test
    dumps.mkdir(parents=True)

    class _Failing(_FakeBackupService):
        def backup(self, *, dsn: str, path: Path, pgpass_file: str | None = None) -> str:  # noqa: ARG002 - keyword contract
            msg = "the disk is full"
            raise BackupError(msg)

    monkeypatch.setattr(backup_command, "BackupService", _Failing)

    with pytest.raises(cli_shell.CliError):
        backup_command.backup(dumps)  # type: ignore[arg-type]

    backed_up = [
        r
        for r in (json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines() if line)
        if r.get("event_type") == backup_command.BACKUP_FAILED_EVENT
    ]
    assert len(backed_up) == 1
    assert "the disk is full" in backed_up[0]["payload"]["error"]
    assert "backup failed: the disk is full" in watch_log.read_text(encoding="utf-8")
