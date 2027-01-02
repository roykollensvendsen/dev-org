"""The line ``status`` prints when main's last finished check run is old (issue #6955).

On 2 January main went forty minutes without a finished check run, and the
loop judged it by a red run from before the fix. While main's last finished
run is over half an hour old, the main watch writes ``main.checks_stale`` to
the trace on every look with that run's time. The overview names the age from
the newest such record, as long as the record itself is recent: a watch that
stopped writing it has seen a newer finished run.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.entries.cli import cli_view

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: The trace event the main watch writes while main's last finished run is old.
STALE_EVENT = "main.checks_stale"

#: A record older than this is from a spell that has ended: the watch looks every few minutes.
RECORD_FRESH = timedelta(minutes=15)

#: Below this many minutes an age is told in minutes, above it in hours.
MINUTES_SHOWN = 120


def _moment(value: object) -> datetime | None:
    """A time from the trace, timezone-aware, or None when it does not read."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _newest(records: Iterable[Mapping[str, object]]) -> tuple[datetime, datetime] | None:
    """When the newest ``main.checks_stale`` record was written, and the last finished run it names."""
    newest: tuple[datetime, datetime] | None = None
    for record in records:
        if record.get("event_type") != STALE_EVENT:
            continue
        payload = record.get("payload")
        written = _moment(record.get("occurred_at"))
        finished = _moment(payload.get("last_finished")) if isinstance(payload, dict) else None
        if written and finished and (newest is None or written > newest[0]):
            newest = (written, finished)
    return newest


def _age(span: timedelta) -> str:
    """A short age: minutes below two hours, hours above."""
    minutes = int(span.total_seconds() // 60)
    return f"{minutes} min" if minutes < MINUTES_SHOWN else f"{minutes // 60} h"


def main_checks_lines(records: Iterable[Mapping[str, object]], now: datetime) -> list[str]:
    """One line naming the age of main's last finished check run, or nothing while it is recent."""
    newest = _newest(records)
    if newest is None or now - newest[0] > RECORD_FRESH:
        return []
    finished = newest[1]
    when = f"{_age(now - finished)} ago, at {cli_view.local(finished):%H.%M}"
    return [f"MAIN last finished check run {when}: main is judged by an old run"]


__all__ = ["RECORD_FRESH", "STALE_EVENT", "main_checks_lines"]
