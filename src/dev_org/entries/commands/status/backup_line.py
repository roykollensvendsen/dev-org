"""The health screen's backup line: when the store was last backed up (issue #4451).

The night watch backs the store up once a day. ``dev-org backup`` journals a
``store.backed_up`` event when it stores a dump, and the watch journals a
``store.backup_missed`` event when a day is left without one. This module
reads those events from the trace records it is given and draws one line, so
a backup that stops shows on the health screen within a day.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

#: The event a stored backup writes.
BACKED_UP = "store.backed_up"
#: The event the watch writes for a day left without a backup.
MISSED = "store.backup_missed"
#: A backup older than this is a missed day: one day, with slack for the
#: watch's round and the backup's own run.
STALE_AFTER = timedelta(hours=26)
#: Below this many hours an age is told in hours, above it in days.
HOURS_SHOWN = 48


def _moment(record: dict[str, object]) -> datetime | None:
    """When the record happened, timezone-aware, or None when unreadable."""
    occurred = record.get("occurred_at")
    if not isinstance(occurred, str):
        return None
    try:
        moment = datetime.fromisoformat(occurred)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _newest(records: list[dict[str, object]], event_type: str) -> datetime | None:
    """The newest moment of ``event_type`` among the records."""
    moments = [_moment(r) for r in records if r.get("event_type") == event_type]
    known = [m for m in moments if m is not None]
    return max(known, default=None)


def _age(moment: datetime, now: datetime) -> str:
    """A short age, in hours below two days and in days above."""
    hours = int((now - moment).total_seconds() // 3600)
    return f"{hours}h ago" if hours < HOURS_SHOWN else f"{hours // 24} days ago"


def backup_lines(records: list[dict[str, object]], *, now: datetime) -> list[str]:
    """The health screen's backup lines: the last stored backup, or the missed day.

    A stored backup within :data:`STALE_AFTER` that no later missed-day event
    contradicts reads as well; anything else names the missed day.
    """
    stored = _newest(records, BACKED_UP)
    missed = _newest(records, MISSED)
    if stored is None:
        return ["", "backup  MISSED: no stored backup of the store on the trace"]
    when = _age(stored, now)
    if now - stored > STALE_AFTER or (missed is not None and missed > stored):
        return ["", f"backup  MISSED: the last stored backup was {when}"]
    return ["", f"backup  last stored {when}"]


__all__ = ["BACKED_UP", "MISSED", "STALE_AFTER", "backup_lines"]
