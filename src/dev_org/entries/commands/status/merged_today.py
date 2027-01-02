"""The issues whose pull request merged today, read from the trace records status already holds (issue #6750).

The TODAY count once asked the durable log for every event of every one of
about 2000 issues, and each ask read the whole events table: minutes in all.
The loop writes each merge to the trace as ``pr.merged`` with the issue's
number, so the merges of today come from the few trace records status reads.
"""

from __future__ import annotations

from datetime import datetime

from dev_org.entries.cli import cli_view

#: The trace record of a merged pull request.
MERGED_EVENT = "pr.merged"


def merged_today(trace_records: list[dict[str, object]], now: datetime) -> set[str]:
    """The issue numbers of the ``pr.merged`` records since local midnight."""
    midnight = now.astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    numbers: set[str] = set()
    for record in trace_records:
        number = _merged_issue(record)
        moment = _moment(record.get("occurred_at"))
        if number is not None and moment is not None and cli_view.local(moment) >= midnight:
            numbers.add(number)
    return numbers


def _merged_issue(record: dict[str, object]) -> str | None:
    """The issue number a ``pr.merged`` record names, or None for any other record."""
    if (record.get("event_type") or record.get("type")) != MERGED_EVENT:
        return None
    payload = record.get("payload")
    issue = payload.get("issue") if isinstance(payload, dict) else None
    if issue:
        return str(issue)
    task_id = str(record.get("task_id") or "")
    number = task_id.removeprefix("t-GH-")
    return number if task_id.startswith("t-GH-") and number.isdigit() else None


def _moment(value: object) -> datetime | None:
    """A record's time, or None when it has none that reads."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None
