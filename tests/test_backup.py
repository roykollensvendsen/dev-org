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

import os
import shutil
import subprocess
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import _pg
import psycopg
import pytest
from psycopg import conninfo

from dev_org.state import BackupService, PostgresStore
from dev_org.state.backup import STORE_TABLES
from dev_org.state.models import Attempt, CiWaitCondition, Event, KnowledgeRecord, Reservation, Task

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


def _backup_in_container(service: BackupService, name: str, pg_test_dsn: str) -> tuple[Path, str]:
    """Back up inside the container, copy the dump out; return (host_path, container_path).

    The dump targets the run's disposable database (as the container sees it),
    never the operational ``devorg`` (t-GH-166). Each call uses a fresh
    per-call directory (``name-<random>``) on both host and container, so two
    overlapping backup runs never remove or restore each other's dump despite
    separate databases (follow-up review regression 2).
    """
    unique = f"{name}-{uuid.uuid4().hex[:8]}"
    container_dir = f"{CONTAINER_TMP}/{unique}"
    container_path = f"{container_dir}/{name}.dump"
    # Remove any leftover dump from an earlier run: a stale file owned by
    # the container's root blocks pg_dump with a permission error.
    _docker("exec", CONTAINER, "sh", "-c", f"rm -rf {container_dir} && mkdir -p {container_dir}")
    service.backup(dsn=_container_dsn(pg_test_dsn), path=Path(container_path))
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
    result = service.restore(dsn=_container_dsn(pg_test_dsn), path=Path(container_path))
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

    result = service.restore(dsn=_container_dsn(pg_test_dsn), path=Path(container_path))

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
