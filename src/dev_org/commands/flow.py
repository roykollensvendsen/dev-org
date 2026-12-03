"""The ``flow`` command: show throughput from the durable event log."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org import service
from dev_org.core.flow import FlowView

if TYPE_CHECKING:
    import argparse


def flow(args: argparse.Namespace) -> int:
    """Report throughput from the durable event log (t-GH-258, epic #198).

    Reads the authoritative store read-only and reports, in the shape of
    section 1d, how the work is flowing: queue counts, lead time, parallelism,
    conflicts, CI time, and stuck work. ``--json`` prints the full report as
    JSON; otherwise it prints a two-line human summary of the same numbers. A
    measure with no data in the log is shown as unknown, never as zero, so an
    empty history is not mistaken for a fast, conflict-free one.
    """
    as_json = bool(getattr(args, "json", False))
    store = service._durable_store(read_only=True)
    if store is None:
        print("dev-org flow: durable log unreachable; nothing to report yet.")  # noqa: T201
        return 0
    view = FlowView(store=store)
    report = view.report()
    report["durable_log_reachable"] = True
    if as_json:
        print(json.dumps(report, indent=2, sort_keys=True, default=str))  # noqa: T201
        return 0
    for line in view.summary(report):
        print(f"dev-org flow: {line}")  # noqa: T201
    return 0
