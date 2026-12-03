"""The ``reconstruct`` command: re-append trace events into the durable log."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from dev_org import service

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
    """
    if service._gate_privileged("reconstruct"):
        return 1
    del args
    trace = service.CONFIG_DIR / "follow.jsonl"
    # Direct durable-store reach is hub-only (issue #211): without believable
    # hub credentials this operator-recovery action refuses to connect at all.
    if not service.hub_credentialed():
        print(  # noqa: T201
            "dev-org reconstruct: durable log unreachable; nothing could be reconstructed"
        )
        return 0
    try:
        dsn = os.environ.get("DEVORG_PG_DSN", service.DEFAULT_HUB_DSN)
        conn = service.psycopg.connect(dsn)
    except Exception:  # noqa: BLE001 - no durable log reachable
        print(  # noqa: T201
            "dev-org reconstruct: durable log unreachable; nothing could be reconstructed"
        )
        return 0
    try:
        store = service.PostgresStore(conn)
        records = service._read_trace_records(trace)
        events = [
            # Each trace record names the run identity it describes (or is
            # task-scoped when it has none); reconstruction preserves that so
            # an attempt's history is rebuilt under its own attempt (issue
            # #193), never mixed into the whole task.
            service._event_from_trace(
                r,
                task_id=str(r.get("task_id") or ""),
                attempt_id=str(r.get("attempt_id") or ""),
            )
            for r in records
            if r.get("task_id") is not None
        ]
        appended = store.reconstruct_events(events)
        total = len(events)
    except Exception:  # noqa: BLE001 - a reconstruction must never crash the CLI
        conn.close()
        print("dev-org reconstruct: could not read the trace; nothing reconstructed")  # noqa: T201
        return 0
    else:
        conn.close()
    print(  # noqa: T201
        f"dev-org reconstruct: appended {appended} event(s) from {total} trace record(s) "
        f"({total - appended} already present, skipped)"
    )
    return 0
