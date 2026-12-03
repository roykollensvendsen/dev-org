"""The ``flow`` command: show throughput from the durable event log."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org import service
from dev_org.core.flow import check_time, flow_report

if TYPE_CHECKING:
    import argparse


def flow(args: argparse.Namespace) -> int:
    """Show throughput from the durable event log: how long CI checks take.

    Reads the authoritative event log and measures each completed CI wait
    from its ``task.waiting`` event to the ``ci.result`` that resolves it
    (issue #265). Issue #258 extends this report with queue counts, lead
    time, parallelism, conflicts, and stuck work. A wait that never resolved
    is not a zero-length wait: with no completed CI wait the check time is
    reported as unknown, never as zero.
    """
    as_json = bool(getattr(args, "json", False))
    store = service._durable_store(read_only=True)
    if store is None:
        report = flow_report([])
        report["durable_log_reachable"] = False
        if as_json:
            print(json.dumps(report, sort_keys=True))  # noqa: T201
        else:
            print("dev-org flow: durable log unreachable; check time unknown.")  # noqa: T201
        return 0
    events = store.all_events()
    report = flow_report(events)
    report["durable_log_reachable"] = True
    if as_json:
        print(json.dumps(report, sort_keys=True))  # noqa: T201
        return 0
    print(_check_time_line(check_time(events)))  # noqa: T201
    return 0


def _format_duration(seconds: float | None) -> str:
    """One measured duration, or ``unknown`` when there is no measurement."""
    if seconds is None:
        return "unknown"
    total = round(seconds)
    minutes, remainder = divmod(total, 60)
    if minutes:
        return f"{minutes}m {remainder:02d}s"
    return f"{remainder}s"


def _check_time_line(measured: object) -> str:
    """The one-line human summary of the CI/check-time measure."""
    waits = int(getattr(measured, "waits", 0))
    if waits == 0:
        return "dev-org flow: check time unknown (no completed CI waits in the durable log)."
    return (
        f"dev-org flow: check time median {_format_duration(getattr(measured, 'median_seconds', None))}, "
        f"p90 {_format_duration(getattr(measured, 'p90_seconds', None))}, "
        f"latest {_format_duration(getattr(measured, 'latest_seconds', None))} "
        f"({waits} CI wait(s))"
    )
