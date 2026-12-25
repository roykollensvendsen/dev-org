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
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import psycopg

from dev_org import cli_shell, settings
from dev_org.commands import durable_store
from dev_org.profile import ProfileError, hub_credentialed, require_hub_dsn
from dev_org.state import BackupError, BackupService, forms
from dev_org.state.backup_check import check_dump
from dev_org.state.models import Event

if TYPE_CHECKING:
    import argparse

#: How many dated dumps the state folder keeps, newest first (t-GH-276).
KEEP = 7
#: The event type this command writes after a successful backup.
BACKED_UP_EVENT = "store.backed_up"
#: The event type this command writes (and the watch logs) on a failed backup.
BACKUP_FAILED_EVENT = "store.backup_failed"
#: The event type a restore check writes, naming the dump, its time and result.
BACKUP_CHECKED_EVENT = "store.backup_checked"
#: The newest dump may be this old before the check calls the backups stale.
MAX_DUMP_AGE = timedelta(days=2)
#: The file beside the dumps that keeps the last restore check's facts.
_LAST_CHECK = "last-check.json"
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
    _require_hub()
    if getattr(args, "check", False):
        return check()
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


def check() -> int:
    """Try the newest dump: restore it into a scratch database and compare rows.

    ``dev-org backup --check`` journals a ``store.backup_checked`` event that
    names the dump, the seconds the restore took and the result, and keeps
    the same facts in a small file ``dev-org doctor`` reads. A check that
    fails, no dump at all, or a newest dump older than two days exits 1.
    """
    directory = _backup_dir()
    newest = next(iter(_kept(directory)), None)
    if newest is None:
        _record_check({"file": "", "seconds": 0.0, "ok": False, "detail": "no dump to check"})
        raise cli_shell.failed(
            "no dump to check", why=f"{directory} holds no dump", next_step="dev-org backup"
        )
    try:
        found = check_dump(dsn=_dsn(), path=newest, service=BackupService(), pgpass_dir=directory)
        payload: dict[str, object] = {
            "file": found.dump,
            "seconds": found.seconds,
            "ok": found.ok,
            "detail": found.detail(),
        }
    except (BackupError, OSError, ProfileError, psycopg.Error) as error:
        payload = {"file": newest.name, "seconds": 0.0, "ok": False, "detail": str(error)}
    _record_check(payload)
    problem = check_problem(directory)
    if problem is not None:
        raise cli_shell.failed("the backup check failed", why=problem, next_step="dev-org doctor")
    cli_shell.result(f"restored {payload['file']} in {payload['seconds']} s: {payload['detail']}")
    return int(cli_shell.Exit.OK)


def check_problem(directory: Path | None = None, now: datetime | None = None) -> str | None:
    """What is wrong with the backups, or None: a failed last check, or a stale dump."""
    directory = directory or _backup_dir()
    newest = next(iter(_kept(directory)), None)
    if newest is None:
        return "no dump has been stored"
    taken = datetime.strptime(newest.name, _DUMP_PATTERN).replace(tzinfo=UTC)
    if (now or datetime.now(UTC)) - taken > MAX_DUMP_AGE:
        return f"the newest dump, {newest.name}, is older than two days"
    last = _last_check(directory)
    if last is not None and not last.get("ok"):
        return f"the last restore check of {last.get('file')} failed: {last.get('detail')}"
    return None


def kept_backups_problem() -> str | None:
    """:func:`check_problem` on a machine that keeps dumps; None where none are kept."""
    directory = _backup_dir()
    if not directory.is_dir():
        return None
    return check_problem(directory)


def _last_check(directory: Path) -> dict[str, object] | None:
    """The facts of the last restore check, or None when none has run."""
    try:
        loaded = json.loads((directory / _LAST_CHECK).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    return loaded if isinstance(loaded, dict) else None


def _record_check(payload: dict[str, object]) -> None:
    """Keep the check's facts for doctor, and journal ``store.backup_checked``."""
    directory = _backup_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / _LAST_CHECK).write_text(json.dumps(payload), encoding="utf-8")
    except OSError:
        pass
    _journal(BACKUP_CHECKED_EVENT, payload)


def _require_hub() -> None:
    """Refuse before touching anything when these credentials do not reach the store."""
    if not hub_credentialed():
        raise cli_shell.unreachable(
            "the durable log cannot be reached",
            why="backup is a hub operation and these credentials do not reach the store",
            next_step="run backup on the hub",
        )


def _backup_dir(root: Path | None = None) -> Path:
    """The folder dated dumps live in: under the shared state folder."""
    return (root or forms.state_dir()) / _BACKUP_DIR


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
    _journal(BACKED_UP_EVENT, {"file": path.name, "size": size})


def _journal(event_type: str, payload: dict[str, object]) -> None:
    """Append one event to the trace and the durable store, best effort (A28)."""
    record: dict[str, object] = {
        "event_type": event_type,
        "task_id": "",
        "title": "",
        "source": "dev-org-backup",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": payload,
    }
    _append_trace(record)
    store = durable_store.open_store()
    if store is None:
        return
    try:
        store.append_event(_as_event(record))
    except Exception:  # noqa: BLE001 - a durable-log write never fails the backup
        return


def _report_failure(error: BaseException) -> None:
    """Write the failure's reason to the trace and the night watch's log.

    A backup that fails must not pass silently: the trace gets a
    ``store.backup_failed`` event with the reason, and the night watch's own
    log (the file its ``log`` function appends) gets the same line so the
    morning report that reads the watch log names it.
    """
    message = str(error) or error.__class__.__name__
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
    trace = settings.CONFIG_DIR / "follow.jsonl"
    try:
        with trace.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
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
    "MAX_DUMP_AGE",
    "backup",
    "check",
    "check_problem",
    "kept_backups_problem",
]
