"""``dev-org flow --pace``: the flow per hour beside the lanes that ran (issue #3376).

Prints one row per hour over the last 24 hours, or from ``--since``: issues
started, pull requests merged and waiting, the median lead time, the machine's
load, the work in progress Little's law implies, and the lanes that ran. The
last lines do the same sum over the whole span, which is steadier than one
hour. ``--json`` prints the figures under ``pace`` in ``dev-org.flow.v1``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow import hourly, pace
from dev_org.core.observe.flow.flow import rate as flow_rate
from dev_org.entries.cli import cli_shell, cli_view
from dev_org.entries.commands.flow import flow_hourly
from dev_org.foundation.support import hub_repo
from dev_org.service import settings

if TYPE_CHECKING:
    import argparse
    from datetime import tzinfo

_COLUMNS = ("started", "merged", "waiting", "median lead", "load", "implied", "lanes")


def _number(value: float | None) -> str:
    return "unknown" if value is None else f"{value:.1f}"


def _lead(seconds: float | None) -> str:
    return "unknown" if seconds is None else cli_view.duration(seconds)


def _cells(row: pace.Pace) -> tuple[str, ...]:
    return (
        str(row.started),
        str(row.merged),
        str(row.waiting),
        _lead(row.lead_median_s),
        _number(row.load),
        _number(row.implied_wip),
        _number(row.lanes_running),
    )


def lines(rows: list[pace.Pace], total: pace.Pace, zone: tzinfo | None = None) -> list[str]:
    """The table, one row per hour, then the sum over the whole span."""
    names = hourly.labels([hourly.Bucket(row.start) for row in rows], zone)
    table: list[tuple[str, ...]] = [("hour", *_COLUMNS)]
    table += [(name, *_cells(row)) for name, row in zip(names, rows, strict=True)]
    widths = [max(len(cell) for cell in column) for column in zip(*table, strict=True)]
    law = (
        f"Little's law: {total.merged_per_hour:.2f} merged an hour x {_lead(total.lead_mean_s)} mean lead"
        f" = {_number(total.implied_wip)} in progress; {_number(total.lanes_running)} lanes running"
    )
    span = (
        f"over {total.hours:.1f} h: {total.started} started, {total.merged} merged, "
        f"{total.waiting} waiting now, median lead {_lead(total.lead_median_s)}, load {_number(total.load)}"
    )
    return [
        *("  ".join(f"{cell:>{width}}" for cell, width in zip(row, widths, strict=True)) for row in table),
        "",
        span,
        law,
        "lead: first pick to merge; implied: merged an hour x mean lead, pull requests waiting included",
        "waiting: ready pull requests at the hour's end; lanes: mean over the hour; load: during checks",
    ]


def show(args: argparse.Namespace) -> int:
    """Print the hourly pace, or its ``dev-org.flow.v1`` document with ``--json``."""
    now = datetime.now(UTC)
    typed = getattr(args, "since", None)
    since = flow_hourly.read_when(str(typed), "--since", now=now) if typed else now - flow_hourly.DEFAULT_SPAN
    since = since.astimezone(UTC)
    if since >= now:
        raise cli_shell.usage(
            f"--since {typed} is not in the past",
            why="the span would be empty: it runs from --since until now",
            next_step="dev-org flow --help",
        )
    records = flow_rate.read_flow_records(settings.CONFIG_DIR / "follow.jsonl", pace.EVENTS)
    rows, total = pace.measure(records, since=since, now=now)
    if bool(getattr(args, "json", False)):
        cli_shell.json_result(
            {
                "schema": "dev-org.flow.v1",
                "read_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "project": hub_repo.hub_repository(),
                "since": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "pace": {"hours": [row.as_document() for row in rows], "total": total.as_document()},
            }
        )
        return int(cli_shell.Exit.OK)
    for line in lines(rows, total):
        cli_shell.result(line)
    return int(cli_shell.Exit.OK)


__all__ = ["lines", "show"]
