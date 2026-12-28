"""The ``reconstruct`` command: re-append trace events into the durable log."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from dev_org import cli_errors, service
from dev_org.commands import privilege
from dev_org.core.log_copy import CopyDivergedError, restore_from_copy
from dev_org.profile import require_hub_dsn
from dev_org.sinks.log_place import copy_place
from dev_org.sinks.records import log_store
from dev_org.state.trace_event import event_from_trace
from dev_org.trace_records import trace as follow_trace

if TYPE_CHECKING:
    import argparse
    import pathlib

    import psycopg

    from dev_org.state.models import Event


def reconstruct(args: argparse.Namespace) -> int:
    """Re-append events from the JSONL trace into the durable log (#154).

    Restores or completes an operator's scrollback. The durable event log is
    append-only (a DELETE is refused at the storage layer), so the only way
    history returns once lost is by re-reading its source and appending. The
    trace is re-read and each event appended with a stable id, so the command
    is idempotent: running it again never duplicates an event already in the
    log. It never deletes anything; reconstruction only adds.

    It is an operator recovery action (section 3): it only appends to the
    durable log and never touches the board or the work.

    Only dated records reach the durable projection (t-GH-617). Every genuine
    loop and delivery event is stamped with its ``occurred_at``; an undated
    line is an observation or a test journal, not a dated attempt event, and
    must never be mirrored into the durable store as history. This keeps a
    constructed-backlog journal (whose records carry no occurrence time) out of
    the operator's durable log even if one ever reaches the live trace.
    """
    privilege.gate_privileged("reconstruct")
    if getattr(args, "from_copy", False):
        return reconstruct_from_copy()
    appended, total = _add_missing_events(_open_log(), service.CONFIG_DIR / "follow.jsonl")
    print(  # noqa: T201
        f"dev-org reconstruct: appended {appended} event(s) from {total} trace record(s) "
        f"({total - appended} already present, skipped)"
    )
    return 0


def _open_log() -> psycopg.Connection:
    """A connection to the durable log, or the one "cannot be read" error.

    Direct durable-store reach is hub-only (issue #211): without believable
    hub credentials this operator-recovery action refuses to connect at all.
    """
    if not service.hub_credentialed():
        raise cli_errors.log_unreadable()
    try:
        return service.psycopg.connect(require_hub_dsn())
    except Exception:  # noqa: BLE001 - no durable log reachable
        raise cli_errors.log_unreadable() from None


def _add_missing_events(conn: psycopg.Connection, trace: pathlib.Path) -> tuple[int, int]:
    """Add the trace's events the log lacks, and close the connection either way.

    Returns how many events were added, and how many the trace holds.
    """
    try:
        store = service.PostgresStore(conn)
        events = _events_that_count(follow_trace.read_trace_records(trace))
        return store.reconstruct_events(events), len(events)
    except Exception:  # noqa: BLE001 - a reconstruction must never crash the CLI
        raise cli_errors.log_unreadable() from None
    finally:
        conn.close()


def _events_that_count(records: list[dict[str, object]]) -> list[Event]:
    """The events of the records that name both a task and a time.

    A record with no task id or no occurrence time is a non-attempt line (an
    observation or a test journal), so it is never mirrored into the durable
    store. Each event keeps the run identity its record names (or is
    task-scoped when it has none), so an attempt's history is rebuilt under
    its own attempt (issue #193), never mixed into the whole task.
    """
    return [
        event_from_trace(
            record,
            task_id=str(record.get("task_id") or ""),
            attempt_id=str(record.get("attempt_id") or ""),
        )
        for record in records
        if record.get("task_id") is not None and record.get("occurred_at") is not None
    ]


def reconstruct_from_copy() -> int:
    """Write the hub's log back from its ``[log] copy`` folder (DEL-R60, t-GH-913).

    Needs no database credentials: it reads the copy folder and only adds to
    the store the lines it lacks, so a second run adds nothing. When the
    store holds a record the copy lacks, nothing changes and it exits 1.
    """
    copy = copy_place()
    if copy is None:
        sys.stdout.write("dev-org reconstruct: no [log] copy folder is named in the hub's settings\n")
        return 1
    store = log_store()
    try:
        restored = restore_from_copy(store.store_path, copy)
    except CopyDivergedError as error:
        sys.stdout.write(f"dev-org reconstruct: changed nothing; {error}\n")
        return 1
    sys.stdout.write(f"dev-org reconstruct: wrote back {restored} record(s) from the copy at {copy}\n")
    return 0
