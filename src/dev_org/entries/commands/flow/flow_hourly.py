"""``dev-org flow --hourly``: the flow drawn bucket by bucket (t-GH-1157).

Reads the trace's merges and attempt ends, cuts the last 24 hours (or
``--since``) into ``--bucket`` widths of ``1h`` or ``30m``, and prints one
row per bucket in local time with a plain-text bar. ``--mark <time>=<label>``
draws a labelled line at a moment; ``--json`` prints the same buckets under
``hourly`` in the ``dev-org.flow.v1`` document.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow import hourly as flow_hourly
from dev_org.core.observe.flow.flow import rate as flow_rate
from dev_org.entries.cli import cli_shell
from dev_org.entries.commands.log import parse_time
from dev_org.service import settings

if TYPE_CHECKING:
    import argparse

DEFAULT_SPAN = timedelta(hours=24)


def read_when(text: str, flag: str, *, now: datetime) -> datetime:
    """A typed time as a moment, local unless it names a zone; else a usage error."""
    typed = text.strip()
    if "T" not in typed and " " in typed:
        typed = typed.replace(" ", "T", 1)
    # A bare time is read on the operator's local clock, the one the rows are
    # drawn in; a clock time with Z or an offset is read as given (t-GH-1186).
    parsed = flow_hourly.zoned_clock(typed, now=now) or parse_time(typed, now=now.astimezone())
    if parsed is None:
        raise cli_shell.usage(
            f'cannot read "{text}" as a time for {flag}',
            why=(
                "the forms are HH:MM, YYYY-MM-DD, YYYY-MM-DDTHH:MM, n s/m/h/d, today, or yesterday (LOG-R20),"
                " read in local time unless a time ends in Z or +HH:MM"
            ),
            next_step="dev-org flow --help",
        )
    return parsed


def _marks(typed: object, *, now: datetime) -> list[flow_hourly.Mark]:
    """Each ``--mark <time>=<label>`` as a mark; one that does not read is a usage error."""
    marks: list[flow_hourly.Mark] = []
    for item in typed if isinstance(typed, list) else []:
        moment, sep, label = str(item).partition("=")
        if not sep or not label.strip():
            raise cli_shell.usage(
                f'cannot read "{item}" as a mark',
                why="a mark is <time>=<label>, for example 14:20=fix landed",
                next_step="dev-org flow --help",
            )
        marks.append(flow_hourly.Mark(read_when(moment, "--mark", now=now), label.strip()))
    return marks


def hourly(args: argparse.Namespace) -> int:
    """Print the hourly chart, or its ``dev-org.flow.v1`` document with ``--json``."""
    now = datetime.now(UTC)
    since_text = getattr(args, "since", None)
    since = read_when(str(since_text), "--since", now=now) if since_text else now - DEFAULT_SPAN
    width = flow_hourly.parse_bucket(getattr(args, "bucket", None) or "1h")
    if width is None:
        raise cli_shell.usage(
            f'cannot read "{args.bucket}" as a bucket width',
            why="a bucket is a whole number of minutes or hours, such as 30m or 1h",
            next_step="dev-org flow --help",
        )
    marks = _marks(getattr(args, "mark", None), now=now)
    records = flow_rate.read_flow_records(settings.CONFIG_DIR / "follow.jsonl")
    rows = flow_hourly.buckets(records, since=since, now=now, width=width)
    if bool(getattr(args, "json", False)):
        cli_shell.json_result(
            {
                "schema": "dev-org.flow.v1",
                "read_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "project": "roykollensvendsen/dev-org",
                "since": since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "hourly": flow_hourly.document(rows, marks, width),
            }
        )
        return int(cli_shell.Exit.OK)
    for line in flow_hourly.render(rows, marks):
        cli_shell.result(line)
    return int(cli_shell.Exit.OK)


__all__ = ["DEFAULT_SPAN", "hourly", "read_when"]
