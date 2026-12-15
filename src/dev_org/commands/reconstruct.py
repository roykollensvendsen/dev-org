"""The ``reconstruct`` command: bring a lost log back from where it was copied.

On a hub (one project, ADR-DEV-030) the log is the project's own, and it is
copied to a second place as it is written (DEL-R60). We can therefore
reconstruct that log from the copy: ``reconstruct`` reads the hub manifest,
rebuilds the hub's file log from its second copy, and never deletes anything
— reconstruction only adds, and is idempotent (issue #154).

Where no hub is set up, the command falls back to its older, durable-log
shape: it re-appends trace events from the ``follow.jsonl`` trace into the
PostgreSQL durable log (issue #154, LOG-R2), restoring or completing the
operator's scrollback. That path stays for the operator's own setup.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from dev_org import cli_shell, service
from dev_org.state import replica

if TYPE_CHECKING:
    import argparse

SUCCESS_TEXT = "dev-org reconstruct: rebuilt the hub's log from its copy ({added} record{s})"
DURABLE_TEXT = (
    "dev-org reconstruct: appended {appended} event(s) from {total} trace "
    "record(s) ({skipped} already present, skipped)"
)


def reconstruct(args: argparse.Namespace) -> int:
    """Rebuild a lost hub log from its second copy, or the durable log's trace.

    On a hub, the manifest names the one project, its log store and the place
    its log is copied to; this command rebuilds the store from that copy,
    adding only what is missing. Without a hub it appends dated events from
    the ``follow.jsonl`` trace into the durable log, idempotently, and never
    deletes anything.
    """
    service._gate_privileged("reconstruct")
    del args
    manifest = replica.read_hub_manifest(service.CONFIG_DIR)
    if manifest is not None:
        return _rebuild_hub_log(manifest)
    return _durable_trace_reconstruct()


def _rebuild_hub_log(manifest: dict[str, str]) -> int:
    """Bring a hub's file log back from its second copy (DEL-R60).

    The copy is the material the machine that held the log is not here to
    provide, so reconstruct needs no durable store connection: it re-appends
    from the copy into the hub's log store, adding only records whose event id
    is not already there (idempotent, never a delete).
    """
    store = service.log_store(manifest["log"])
    mirror = replica.LogReplica(store, manifest["replica"])
    added = mirror.rebuild()
    plural = "s" if added != 1 else ""
    print(SUCCESS_TEXT.format(added=added, s=plural))  # noqa: T201
    return int(cli_shell.Exit.OK)


def _durable_trace_reconstruct() -> int:
    """Re-append dated events from the JSONL trace into the durable log (#154)."""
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
        DURABLE_TEXT.format(
            appended=appended,
            total=total,
            skipped=total - appended,
        )
    )
    return int(cli_shell.Exit.OK)


__all__ = ["DURABLE_TEXT", "SUCCESS_TEXT", "reconstruct"]
