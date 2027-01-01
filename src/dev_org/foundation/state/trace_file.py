"""Safe writes to the follow trace, the loop's ``follow.jsonl`` (issue #2076).

On 20 December a check rewrote the live trace in place while another check
was still copying it, and 167,926 rows were lost. Every writer now goes
through this module: an append holds a shared lock, and a whole rewrite
holds the exclusive lock, writes a temporary file in the same folder and
swaps it in with ``os.replace``, so a reader never sees a half-written trace.
The lock lives in a file of its own beside the trace, because the trace's
own inode changes on every swap.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import pathlib
import shutil
import tempfile
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator


#: The record shape every line of the trace has (LOG-R22, issue #5777); the
#: event store's rows name the same one in ``Event.schema_version``.
EVENT_SCHEMA = "dev-org.event.v1"


def lock_path(trace: pathlib.Path) -> pathlib.Path:
    """The lock file every writer of ``trace`` takes."""
    return trace.with_name(trace.name + ".lock")


@contextlib.contextmanager
def locked(trace: pathlib.Path, *, exclusive: bool) -> Iterator[None]:
    """Hold the trace's lock: shared for an append, exclusive for a rewrite."""
    trace.parent.mkdir(parents=True, exist_ok=True)
    with lock_path(trace).open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def append_record(trace: pathlib.Path, record: dict[str, object]) -> None:
    """Append one record as a JSON line, under the shared lock.

    The line names its shape in ``schema``; a record that already names one keeps it.
    """
    line = {"schema": EVENT_SCHEMA, **record}
    with locked(trace, exclusive=False), trace.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line) + "\n")


def replace_whole(trace: pathlib.Path, lines: list[str]) -> None:
    """Write ``lines`` to a temporary file beside ``trace`` and swap it in.

    The caller holds the exclusive lock.
    """
    fd, name = tempfile.mkstemp(prefix=trace.name + ".", suffix=".tmp", dir=trace.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.writelines(line + "\n" for line in lines)
            handle.flush()
            os.fsync(handle.fileno())
        pathlib.Path(name).replace(trace)
    except BaseException:
        with contextlib.suppress(OSError):
            pathlib.Path(name).unlink()
        raise


def back_up(trace: pathlib.Path) -> pathlib.Path:
    """Copy the trace to a backup of this check's own, under the exclusive lock.

    The name carries a fresh random part, so two checks never share a backup.
    """
    fd, name = tempfile.mkstemp(prefix=trace.name + ".check-bak.", dir=trace.parent)
    os.close(fd)
    with locked(trace, exclusive=True):
        shutil.copyfile(trace, name)
    return pathlib.Path(name)


#: A backup older than this belongs to no running check (issue #5780).
LEFTOVER_AGE_SECONDS = 3600


def sweep_leftovers(
    trace: pathlib.Path, *, now: float, older_than: float = LEFTOVER_AGE_SECONDS
) -> list[pathlib.Path]:
    """Remove old check backups that hold nothing the live trace lacks, and name them.

    A check killed outright never merges its backup back, and each one is a
    whole copy of the trace (issue #5780). A backup older than ``older_than``
    seconds whose bytes all begin the live trace is removed; any other is kept.
    """
    if not trace.exists():
        return []
    removed: list[pathlib.Path] = []
    with locked(trace, exclusive=False):
        for copy in sorted(trace.parent.glob(trace.name + ".check-bak.*")):
            if _is_old(copy, now - older_than) and _is_prefix(copy, trace):
                with contextlib.suppress(OSError):
                    copy.unlink()
                    removed.append(copy)
    return removed


def _is_old(copy: pathlib.Path, cutoff: float) -> bool:
    """Whether ``copy`` was last written before ``cutoff``."""
    try:
        return copy.stat().st_mtime < cutoff
    except OSError:
        return False


def _is_prefix(copy: pathlib.Path, trace: pathlib.Path) -> bool:
    """Whether every byte of ``copy`` begins ``trace``, read a piece at a time."""
    try:
        with copy.open("rb") as start, trace.open("rb") as whole:
            while chunk := start.read(1 << 20):
                if whole.read(len(chunk)) != chunk:
                    return False
    except OSError:
        return False
    return True


def shrank_record(*, backup_rows: int, trace_rows: int, backup: pathlib.Path) -> dict[str, object]:
    """The ``trace.shrank`` record: the trace held fewer rows than its backup."""
    return {
        "schema": EVENT_SCHEMA,
        "event_type": "trace.shrank",
        "task_id": "",
        "source": "dev-org-check",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"backup_rows": backup_rows, "trace_rows": trace_rows, "backup": str(backup)},
    }


def merge_back(backup: pathlib.Path, trace: pathlib.Path) -> None:
    """Merge a check's backup with rows appended to the trace meanwhile.

    The backup's rows are kept, then any row of the current trace not in the
    backup follows (issue #167). It runs under the exclusive lock and swaps
    the result in whole. When the trace has fewer rows than the backup,
    something cut it: the merge journals ``trace.shrank`` with both counts
    and leaves the backup in place; otherwise the backup is removed.
    """
    with locked(trace, exclusive=True):
        try:
            before = backup.read_text(encoding="utf-8").splitlines()
            current = trace.read_text(encoding="utf-8").splitlines() if trace.exists() else []
        except OSError:
            return  # a merge failure leaves the backup and trace as they are
        seen = set(before)
        merged = before + [line for line in current if line not in seen]
        shrank = len(current) < len(before)
        if shrank:
            record = shrank_record(backup_rows=len(before), trace_rows=len(current), backup=backup)
            merged.append(json.dumps(record))
        try:
            replace_whole(trace, merged)
            if not shrank:
                backup.unlink()
        except OSError:
            return
