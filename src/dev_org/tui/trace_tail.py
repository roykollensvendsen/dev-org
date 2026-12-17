"""The loop's trace read a piece at a time, keeping only what the screens need (issue #1339).

``dev-org top`` used to read the whole trace again every two seconds; on a
121 MB trace one refresh took longer than the gap between two. A
:class:`TraceTail` remembers how far it has read, by byte offset, and parses
only the lines appended since. It keeps today's records and the start of any
delivery still running, and starts again from the top if the file shrank.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.tui import real_world

if TYPE_CHECKING:
    from pathlib import Path

Record = dict[str, object]

#: A start older than this with no end is a lost or leaked record, not a busy lane:
#: a delivery has 30 minutes, and an old loop finishing its work a few more.
STALE_START = timedelta(hours=6)


def _moment(record: Record) -> datetime | None:
    raw = record.get("occurred_at")
    if not isinstance(raw, str):
        return None
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _midnight(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def _dates(midnight: datetime, now: datetime) -> tuple[bytes, ...]:
    """Every calendar date a moment from midnight to now can carry, in any time zone."""
    first = (midnight.astimezone(UTC) - timedelta(days=1)).date()
    last = (now.astimezone(UTC) + timedelta(days=1)).date()
    days = (last - first).days
    return tuple(str(first + timedelta(days=n)).encode() for n in range(days + 1))


class TraceTail:
    """The records of one trace file the screens need, read again only where it grew."""

    def __init__(self, path: Path) -> None:
        """Nothing read yet; the first :meth:`read` reads the whole file once."""
        self.path = path
        self.offset = 0
        self.today: list[Record] = []
        self.open: dict[int, Record] = {}
        self.midnight: datetime | None = None

    def _restart(self) -> None:
        self.offset = 0
        self.today = []
        self.open = {}

    def _keep(self, record: Record, midnight: datetime) -> None:
        kind = record.get("event_type")
        if kind in real_world.STARTS or kind in real_world.ENDS:
            payload = record.get("payload")
            number = real_world.issue_number(
                payload.get("external_id") if isinstance(payload, dict) else None
            )
            if number is not None:
                if kind in real_world.STARTS:
                    self.open[number] = record
                else:
                    self.open.pop(number, None)
        moment = _moment(record)
        if moment is not None and moment >= midnight:
            self.today.append(record)

    def read(self, now: datetime) -> list[Record]:
        """Today's records plus the start of each delivery still running, oldest first."""
        midnight = _midnight(now)
        if self.midnight is not None and midnight != self.midnight:
            self.today = [r for r in self.today if (m := _moment(r)) is not None and m >= midnight]
        self.midnight = midnight
        try:
            size = self.path.stat().st_size
        except OSError:
            self._restart()
            return []
        if size < self.offset:
            self._restart()
        if size > self.offset:
            with self.path.open("rb") as handle:
                handle.seek(self.offset)
                chunk = handle.read(size - self.offset)
            end = chunk.rfind(b"\n") + 1  # a line still being written waits for the next read
            self.offset += end
            dates = _dates(midnight, now)
            for line in chunk[:end].splitlines():
                # Most of a long trace is older days; only lines that may matter are parsed.
                if (
                    b"delivery." not in line
                    and b"loop.picked" not in line
                    and not any(d in line for d in dates)
                ):
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError, UnicodeDecodeError:
                    continue
                if isinstance(record, dict):
                    self._keep(record, midnight)
        today = {id(r) for r in self.today}
        since = now - STALE_START
        older = [
            r
            for r in self.open.values()
            if id(r) not in today and (m := _moment(r)) is not None and m >= since
        ]
        return [*older, *self.today]
