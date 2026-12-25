"""A backup counts only when a restore of it has been tried (issue #4284).

``dev-org backup --check`` restores the newest dump into a scratch database
of its own, compares each table's rows with what the dump holds, and drops
the scratch database again. These tests drive it with a fake database tool
and fake database calls, so they record every place the check writes and
prove the real store's database is only asked to create and drop the
scratch one.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from psycopg import conninfo

from dev_org import cli, cli_shell, settings
from dev_org.commands import backup as backup_command
from dev_org.commands import doctor as doctor_module
from dev_org.commands import durable_store
from dev_org.commands import lessons as lessons_module
from dev_org.commands.doctor import checks as doctor_checks
from dev_org.state import backup_check, forms
from dev_org.state.backup import count_copy_rows

if TYPE_CHECKING:
    from pathlib import Path

REAL_DSN = "host=localhost dbname=devorg user=postgres"
DUMP_ROWS = {"devorg_tasks": 2, "devorg_events": 3}


class _FakeService:
    """A backup service that records the databases it restores into."""

    def __init__(self) -> None:
        self.restored_into: list[str] = []
        self.read: list[Path] = []

    def dump_row_counts(self, *, path: Path) -> dict[str, int]:
        self.read.append(path)
        return dict(DUMP_ROWS)

    def write_pgpass(self, *, dsn: str, path: Path) -> None:
        del dsn, path

    def restore(self, *, dsn: str, path: Path, wipe_tables: bool, pgpass_file: str | None) -> None:
        assert not wipe_tables
        del path, pgpass_file
        self.restored_into.append(dsn)


def _dbname(dsn: str) -> str:
    return str(conninfo.conninfo_to_dict(dsn)["dbname"])


@pytest.fixture
def fake_db(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    """Replace the database calls; record every statement and count read."""
    seen: dict[str, list[str]] = {"admin": [], "counted": []}

    def admin(dsn: str, statement: object) -> None:
        seen["admin"].append(f"{_dbname(dsn)}: {statement}")

    def row_counts(dsn: str, tables: list[str]) -> dict[str, int]:
        seen["counted"].append(_dbname(dsn))
        return {table: DUMP_ROWS[table] for table in tables}

    monkeypatch.setattr(backup_check, "admin", admin)
    monkeypatch.setattr(backup_check, "row_counts", row_counts)
    return seen


def test_check_restores_into_a_scratch_database_and_never_the_real_store(
    tmp_path: Path, fake_db: dict[str, list[str]]
) -> None:
    """The restore and the count go to a scratch database, which is dropped again."""
    service = _FakeService()
    result = backup_check.check_dump(
        dsn=REAL_DSN,
        path=tmp_path / "store-20261225-000000.dump",
        service=service,  # type: ignore[arg-type]
        pgpass_dir=tmp_path,
    )

    assert result.ok
    assert result.dump == "store-20261225-000000.dump"
    scratch = _dbname(service.restored_into[0])
    assert scratch.startswith(backup_check.SCRATCH_PREFIX)
    assert "devorg" not in {_dbname(dsn) for dsn in service.restored_into}
    assert fake_db["counted"] == [scratch]
    statements = fake_db["admin"]
    assert len(statements) == 2
    assert all(scratch in text for text in statements)
    # The real store's database is only asked to create and drop the scratch one.
    assert statements[0].startswith("devorg: ")
    assert "CREATE DATABASE" in statements[0]
    assert "DROP DATABASE" in statements[1]


def test_check_names_a_table_whose_rows_differ(
    tmp_path: Path, fake_db: dict[str, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A restored table with fewer rows than the dump fails the check."""
    del fake_db
    monkeypatch.setattr(
        backup_check, "row_counts", lambda _dsn, _tables: {"devorg_tasks": 2, "devorg_events": 1}
    )
    result = backup_check.check_dump(
        dsn=REAL_DSN,
        path=tmp_path / "x.dump",
        service=_FakeService(),  # type: ignore[arg-type]
        pgpass_dir=tmp_path,
    )
    assert not result.ok
    assert result.detail() == "devorg_events dump=3 restored=1"


def test_copy_rows_are_counted_per_table() -> None:
    """The data script's COPY blocks give each table's row count."""
    script = (
        "SET x;\n"
        "COPY public.devorg_tasks (id) FROM stdin;\nt-1\nt-2\n\\.\n"
        "COPY public.devorg_events (id) FROM stdin;\n\\.\n"
    )
    assert count_copy_rows(script) == {"devorg_tasks": 2, "devorg_events": 0}


@pytest.fixture
def dumps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_db: dict[str, list[str]]) -> Path:
    """A throwaway state and config folder for ``dev-org backup --check``."""
    del fake_db
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setattr(forms, "state_dir", lambda: tmp_path / "state")
    monkeypatch.setattr(settings, "CONFIG_DIR", config)
    monkeypatch.setattr(backup_command, "hub_credentialed", lambda: True)
    monkeypatch.setattr(durable_store, "open_store", lambda **_: None)
    monkeypatch.setattr(backup_command, "BackupService", _FakeService)
    monkeypatch.setenv("DEVORG_PG_DSN", REAL_DSN)
    folder = tmp_path / "state" / "store-backups"
    folder.mkdir(parents=True)
    return folder


def _dump(folder: Path, age: timedelta) -> Path:
    path = folder / (datetime.now(UTC) - age).strftime("store-%Y%m%d-%H%M%S.dump")
    path.write_bytes(b"dump")
    return path


def _checked_events(config: Path) -> list[dict[str, dict[str, object]]]:
    lines = (config / "follow.jsonl").read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines if line]
    return [r for r in records if r["event_type"] == backup_command.BACKUP_CHECKED_EVENT]


class _Args:
    check = True


def test_check_command_journals_the_dump_its_time_and_result(dumps: Path) -> None:
    """``dev-org backup --check`` journals one store.backup_checked event."""
    newest = _dump(dumps, timedelta(hours=3))
    _dump(dumps, timedelta(days=1))

    assert backup_command.backup(_Args()) == 0  # type: ignore[arg-type]

    events = _checked_events(dumps.parent.parent / "config")
    assert len(events) == 1
    payload = events[0]["payload"]
    assert payload["file"] == newest.name
    assert payload["ok"] is True
    assert isinstance(payload["seconds"], float)


def test_a_failed_check_exits_with_an_error_and_shows_in_doctor(
    dumps: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rows that differ fail the command, and doctor's backup note names it."""
    _dump(dumps, timedelta(hours=1))
    monkeypatch.setattr(
        backup_check, "row_counts", lambda _dsn, _tables: {"devorg_tasks": 0, "devorg_events": 3}
    )

    with pytest.raises(cli_shell.CliError):
        backup_command.backup(_Args())  # type: ignore[arg-type]

    note = doctor_checks.backup_note()
    assert note is not None
    assert "devorg_tasks dump=2 restored=0" in note.found


def test_a_newest_dump_older_than_two_days_exits_with_an_error_and_shows_in_doctor(dumps: Path) -> None:
    """A stale newest dump fails the check even when its restore succeeds."""
    _dump(dumps, timedelta(days=3))

    with pytest.raises(cli_shell.CliError):
        backup_command.backup(_Args())  # type: ignore[arg-type]

    note = doctor_checks.backup_note()
    assert note is not None
    assert "older than two days" in note.found


def _hold_doctor(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hold every doctor seam but the backup note, so the command runs in a test."""
    rows = [doctor_checks.Row(name=name, state="ok", found="fine") for name in doctor_checks.CHECK_NAMES]
    monkeypatch.setattr(doctor_module, "_rows", lambda: rows)
    monkeypatch.setattr(doctor_module, "_version", lambda: "1.0.0")
    monkeypatch.setattr(doctor_module, "_loop_running", lambda: False)
    monkeypatch.setattr(doctor_module, "_check_scratch_disk", lambda: None)
    monkeypatch.setattr(doctor_module, "_kept_note", lambda: None)
    monkeypatch.setattr(doctor_module, "_leftover_process_note", lambda: None)
    monkeypatch.setattr(lessons_module, "doctor_note", lambda _repo, _run: None)
    monkeypatch.setattr(
        doctor_module,
        "generation_report",
        lambda: (["generation   none", "installed    none"], 0),
    )


def test_the_doctor_command_shows_a_stale_backup_note(
    dumps: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Running the real doctor names a newest dump older than two days."""
    _dump(dumps, timedelta(days=3))
    _hold_doctor(monkeypatch)

    assert cli.main(["doctor"]) == 0
    lines = capsys.readouterr().out.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("  backup "))
    block = " ".join(lines[start : start + 3]).split()
    assert "older than two days" in " ".join(block)
