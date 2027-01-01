"""The ``backup`` command: store the durable log's history for a week (t-GH-276).

``dev-org backup`` runs the existing backup service over the durable log
store (the PostgreSQL database that holds the loop's events, attempts and
sessions) and writes a dated dump under dev-org's state folder. Every run
keeps the last seven dumps and then deletes the older ones, and appends a
``store.backed_up`` event naming the dump and its size, so a morning report
can see that the night's backup ran and how big it was. The night watch runs
the command once a day.

When the backup fails the reason is written to the same event trace
(``follow.jsonl``) and to the night watch's own log with the word that
explains the failure, instead of passing silently, so a lost night is a line
somebody reads, not a gap nobody saw. The command is a hub-only operation: on
a node or a session context without believable hub credentials it refuses
before touching anything, exactly as the live store reads do (issue #211).

``dev-org backup --check`` proves the newest dump restores (ADR-DEV-046): it
restores the dump into a database of its own, reads back each table's row count
(what the dump holds), removes that database again, and journals a
``store.backup_checked`` event naming the dump, the restore time and the result.
A dump that fails to restore, or a newest dump older than two days, exits 1 and
is shown by ``dev-org doctor``.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.entries.cli import cli_shell, durable_store
from dev_org.entries.commands.work import work_import
from dev_org.foundation.archive.backlog import backup_write
from dev_org.foundation.state import (
    MAX_DUMP_AGE_DAYS,
    BackupCheck,
    BackupError,
    BackupService,
    CheckResult,
    forms,
)
from dev_org.foundation.state.models import Event
from dev_org.foundation.state.trace_file import append_record
from dev_org.foundation.support.profile import (
    ProfileError,
    hide_store_password,
    hub_credentialed,
    require_hub_dsn,
)
from dev_org.service import settings

if TYPE_CHECKING:
    import argparse

#: How many dated dumps the state folder keeps, newest first (t-GH-276): one
#: dump a night for the same kept time as the backlog backup (LOG-R29).
KEEP = backup_write.KEPT_DAYS
#: The event type this command writes after a successful backup.
BACKED_UP_EVENT = "store.backed_up"
#: The event type this command writes (and the watch logs) on a failed backup.
BACKUP_FAILED_EVENT = "store.backup_failed"
#: The event type ``--check`` writes, naming the dump, the restore time and the result.
BACKUP_CHECKED_EVENT = "store.backup_checked"
#: The organization and project the loop's own bookkeeping events use (A28).
_ORGANIZATION_ID = "o-1"
_PROJECT_ID = "p-1"

#: The name under the state folder where dated dumps live.
_BACKUP_DIR = "store-backups"
#: The dump filename shape, with the moment it was taken, so a lexicographic
#: sort is also chronological and the retention is just ``keep the newest K``.
_DUMP_PATTERN = "store-%Y%m%d-%H%M%S.dump"


def _dsn() -> str:
    """The durable store's connection string, as every hub command reads it."""
    return require_hub_dsn()


def backup(args: argparse.Namespace) -> int:
    """Run one backup of the durable store and keep the newest seven dumps.

    ``dev-org backup`` reads the durable log's connection string the way the
    other hub commands do, writes a dated dump under the state folder, deletes
    every dump but the newest seven, and journals a ``store.backed_up`` event
    naming the file and its size. A failed backup journals the reason to the
    trace and the night watch's log instead of passing silently. The password
    in the connection string never reaches a tool's command line; it is
    carried in a mode 600 password file. Exits 1 on failure and 3 when the
    hub credentials are not believable.
    """
    if getattr(args, "check", False):
        return _check()
    del args
    if not hub_credentialed():
        raise cli_shell.unreachable(
            "the durable log cannot be reached",
            why="backup is a hub operation and these credentials do not reach the store",
            next_step="run backup on the hub",
        )
    directory = _backup_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / datetime.now(UTC).strftime(_DUMP_PATTERN)
    pgpass = directory / f".{path.name}.pgpass"
    try:
        backup_service = BackupService()
        pgpass_path = backup_service.write_pgpass(dsn=_dsn(), path=pgpass)
        file = backup_service.backup(dsn=_dsn(), path=path, pgpass_file=pgpass_path)
        size = Path(file).stat().st_size
    except (BackupError, OSError, ProfileError) as error:
        _report_failure(error)
        _prune(directory)
        raise cli_shell.failed(
            "the backup failed",
            why=str(error),
            next_step="dev-org doctor",
        ) from None
    finally:
        _remove_pgpass(pgpass)
    _journal_backed_up(path=path, size=size)
    _prune(directory)
    kept = _kept(directory)
    cli_shell.result(f"stored {path.name} ({size} bytes); kept the newest {kept} dump(s)")
    return int(cli_shell.Exit.OK)


def import_tasks(args: argparse.Namespace) -> int:
    """Read a dev-org.work.v2 task file into an empty dev-org.

    dev-org import FILE saves every task in the file, dependencies and
    tracker numbers included. A file in another format, a dependency on a
    task the file does not hold, or a store that already holds tasks is
    refused before anything is written (issue #4328). It lives beside the
    backup because an export is a kept copy that this reads back.
    """
    count = work_import.import_file(getattr(args, "file", None))
    cli_shell.result(f"imported {count} tasks")
    return int(cli_shell.Exit.OK)


def _backup_dir(root: Path | None = None) -> Path:
    """The folder dated dumps live in: under the shared state folder."""
    return forms.backup_dir(root)


def _check() -> int:
    """``dev-org backup --check``: prove the newest dump restores (ADR-DEV-046).

    The newest dump is restored into a database of its own and its per-table row
    counts read back (what the dump holds); the database is then removed, so the
    real store is never written to. A dump that fails to restore, or a newest
    dump older than :data:`~dev_org.foundation.state.backup_check.MAX_DUMP_AGE_DAYS` days,
    exits 1 and journals a ``store.backup_checked`` event naming the failure, so
    ``dev-org doctor`` shows it. Exits 3 when the hub credentials do not reach
    the store.
    """
    if not hub_credentialed():
        raise cli_shell.unreachable(
            "the durable log cannot be reached",
            why="the backup check is a hub operation and these credentials do not reach the store",
            next_step="run backup --check on the hub",
        )
    result = _check_newest(_backup_dir())
    _write_check_state(result)
    _journal_backup_checked(result)
    if not result.ok:
        raise cli_shell.failed(
            "the backup check failed", why=result.detail, next_step="dev-org backup --check"
        )
    cli_shell.result(f"checked {result.dump}: {result.detail} ({result.seconds:.1f}s)")
    return int(cli_shell.Exit.OK)


def _check_newest(directory: Path) -> CheckResult:
    """The outcome of checking the newest dump: missing, stale, or restored."""
    newest = BackupCheck.newest_dump(directory)
    if newest is None:
        return CheckResult(dump="", seconds=0.0, ok=False, counts={}, detail="no store dump exists yet")
    age = BackupCheck.dump_age_days(newest, datetime.now(UTC))
    if age > MAX_DUMP_AGE_DAYS:
        detail = f"the newest dump is {age:.0f} days old; take a fresh backup with dev-org backup"
        return CheckResult(dump=newest.name, seconds=0.0, ok=False, counts={}, detail=detail)
    pgpass = directory / f".{newest.name}.pgpass"
    try:
        return BackupCheck().check(dsn=_dsn(), path=newest, pgpass_path=pgpass)
    except (ProfileError, OSError) as error:
        return CheckResult(dump=newest.name, seconds=0.0, ok=False, counts={}, detail=str(error))
    finally:
        _remove_pgpass(pgpass)


def _prune(directory: Path) -> None:
    """Delete every dump but the newest :data:`KEEP`, oldest first."""
    kept = _kept(directory)
    for old in kept[KEEP:]:
        try:
            old.unlink()
        except OSError:
            continue


def _kept(directory: Path) -> list[Path]:
    """The dated dumps in ``directory``, newest first (the retention order)."""
    try:
        dumps = [p for p in directory.glob("store-*.dump") if p.is_file()]
    except OSError:
        return []
    return sorted(dumps, key=lambda p: p.name, reverse=True)


def _remove_pgpass(path: Path) -> None:
    """Drop the mode 600 password file when it was written."""
    try:
        path.unlink()
    except OSError:
        return


def _journal_backed_up(*, path: Path, size: int) -> None:
    """Append the ``store.backed_up`` event to the trace and the durable store.

    Best-effort, like every bookkeeping write in the loop (A28): a trace or
    durable-store failure never fails the backup that already made its dump.
    The event names the file and its size so a report can say the night's
    backup ran and how big it was.
    """
    record: dict[str, object] = {
        "event_type": BACKED_UP_EVENT,
        "task_id": "",
        "title": "",
        "source": "dev-org-backup",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"file": path.name, "size": size},
    }
    _journal(record)


def _journal_backup_checked(result: CheckResult) -> None:
    """Append the ``store.backup_checked`` event to the trace and the durable store.

    Best-effort, exactly as ``_journal_backed_up`` is (A28). The event names
    the dump, the time the restore took and the result, so a report can say
    the backup was proven, and why not when it was not.
    """
    record: dict[str, object] = {
        "event_type": BACKUP_CHECKED_EVENT,
        "task_id": "",
        "title": "",
        "source": "dev-org-backup-check",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {
            "file": result.dump,
            "seconds": result.seconds,
            "result": "ok" if result.ok else "failed",
            "detail": hide_store_password(result.detail),
            "rows": result.counts,
        },
    }
    _journal(record)


def _journal(record: dict[str, object]) -> None:
    """Append one record to the trace and the durable store, best effort (A28)."""
    _append_trace(record)
    store = durable_store.open_store()
    if store is None:
        return
    try:
        store.append_event(_as_event(record))
    except Exception:  # noqa: BLE001 - a durable-log write never fails the backup
        return


def _write_check_state(result: CheckResult) -> None:
    """Record the last check's outcome where ``dev-org doctor`` reads it (ADR-DEV-046)."""
    payload: dict[str, object] = {
        "checked_at": datetime.now(UTC).isoformat(),
        "dump": result.dump,
        "seconds": result.seconds,
        "result": "ok" if result.ok else "failed",
        "detail": result.detail,
    }
    path = forms.backup_check_result_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_text(json.dumps(payload), encoding="utf-8")
    except OSError:
        return


def _report_failure(error: BaseException) -> None:
    """Write the failure's reason to the trace and the night watch's log.

    A backup that fails must not pass silently: the trace gets a
    ``store.backup_failed`` event with the reason, and the night watch's own
    log (the file its ``log`` function appends) gets the same line so the
    morning report that reads the watch log names it.
    """
    message = hide_store_password(str(error) or error.__class__.__name__)
    record: dict[str, object] = {
        "event_type": BACKUP_FAILED_EVENT,
        "task_id": "",
        "title": "",
        "source": "dev-org-backup",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"error": message},
    }
    _append_trace(record)
    watch_log = settings.CONFIG_DIR / "night-watch.log"
    try:
        with watch_log.open("a", encoding="utf-8") as handle:
            handle.write(f"{datetime.now(UTC).strftime('%H:%M:%S')} backup failed: {message}\n")
    except OSError:
        return


def _append_trace(record: dict[str, object]) -> None:
    """Append one record to the ``follow.jsonl`` trace, best effort."""
    try:
        append_record(settings.CONFIG_DIR / "follow.jsonl", record)
    except OSError:
        return


def _as_event(record: dict[str, object]) -> Event:
    """One durable Event for a trace record the command wrote itself.

    The id is a fresh uuid so two failures or successful dumps never collide;
    the source and the organisation/project ids match the loop's own
    bookkeeping events (A28).
    """
    occurred = record.get("occurred_at")
    occurred_at = datetime.fromisoformat(str(occurred)) if occurred else datetime.now(UTC)
    payload = record.get("payload")
    return Event(
        id=f"ev-{uuid.uuid4().hex[:12]}",
        event_type=str(record.get("event_type") or "task.progress"),
        organization_id=_ORGANIZATION_ID,
        project_id=_PROJECT_ID,
        task_id=str(record.get("task_id") or "") or None,
        source=str(record.get("source") or "dev-org-backup"),
        occurred_at=occurred_at,
        recorded_at=occurred_at,
        payload=payload if isinstance(payload, dict) else {},
    )


__all__ = [
    "BACKED_UP_EVENT",
    "BACKUP_CHECKED_EVENT",
    "BACKUP_FAILED_EVENT",
    "KEEP",
    "backup",
]
