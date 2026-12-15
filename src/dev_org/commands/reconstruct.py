"""The ``reconstruct`` command: re-append trace events into the durable log."""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING

from dev_org import hub_log, service
from dev_org.core.log_copy import restore_from_copy

if TYPE_CHECKING:
    import argparse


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
    service._gate_privileged("reconstruct")
    if getattr(args, "from_copy", False):
        return reconstruct_from_copy()
    trace = service.CONFIG_DIR / "follow.jsonl"
    # Direct durable-store reach is hub-only (issue #211): without believable
    # hub credentials this operator-recovery action refuses to connect at all.
    if not service.hub_credentialed():
        raise service._log_unreadable()
    try:
        dsn = os.environ.get("DEVORG_PG_DSN", service.DEFAULT_HUB_DSN)
        conn = service.psycopg.connect(dsn)
    except Exception:  # noqa: BLE001 - no durable log reachable
        raise service._log_unreadable() from None
    try:
        store = service.PostgresStore(conn)
        records = service._read_trace_records(trace)
        events = [
            # Each trace record names the run identity it describes (or is
            # task-scoped when it has none); reconstruction preserves that so
            # an attempt's history is rebuilt under its own attempt (issue
            # #193), never mixed into the whole task. A record with no task id
            # or no occurrence time is a non-attempt line (an observation or a
            # test journal), so it is never mirrored into the durable store.
            service._event_from_trace(
                r,
                task_id=str(r.get("task_id") or ""),
                attempt_id=str(r.get("attempt_id") or ""),
            )
            for r in records
            if r.get("task_id") is not None and r.get("occurred_at") is not None
        ]
        appended = store.reconstruct_events(events)
        total = len(events)
    except Exception:  # noqa: BLE001 - a reconstruction must never crash the CLI
        conn.close()
        raise service._log_unreadable() from None
    else:
        conn.close()
    print(  # noqa: T201
        f"dev-org reconstruct: appended {appended} event(s) from {total} trace record(s) "
        f"({total - appended} already present, skipped)"
    )
    return 0


def reconstruct_from_copy() -> int:
    """Write the hub's log store back from its copy (DEL-R60, t-GH-913).

    Only the lines the store lacks are added, so a second run adds nothing.
    When the store holds a record the copy lacks, nothing changes and the
    command exits 1. It reads two folders and needs no database credentials.
    """
    copy = hub_log.log_copy_place()
    if copy is None:
        sys.stderr.write(
            "dev-org reconstruct: no log copy is set; name one as copy under [log] in the settings\n"
        )
        return 1
    store = service.log_store()
    copy_path = copy / store.store_path.name
    added = restore_from_copy(store.store_path, copy_path)
    if added is None:
        sys.stderr.write(
            f"dev-org reconstruct: the store at {store.store_path} holds a record the copy at "
            f"{copy_path} lacks; nothing was changed\n"
        )
        return 1
    sys.stdout.write(f"dev-org reconstruct: wrote back {added} line(s) from the copy at {copy_path}\n")
    return 0
