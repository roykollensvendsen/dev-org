"""The loop's trace read a piece at a time, for the ``follow`` document (issues #1339, #1342).

``dev-org top`` used to read the whole trace again every two seconds; on a
121 MB trace one refresh took longer than the gap between two. A
:class:`TraceTail` remembers how far it has read, by byte offset, and parses
only the lines appended since. It keeps today's records and the start of any
delivery still running, and starts again from the top if the file shrank.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

Record = dict[str, object]

#: The loop's trace marks a delivery's start with ``loop.picked``; ``delivery.started``
#: is the event store's name for it, kept for traces that carry it.
STARTS = ("loop.picked", "delivery.started")
#: ``loop.delivered`` ends a delivery that stopped before ``delivery.ended`` was written.
ENDS = ("delivery.ended", "loop.delivered")


def issue_number(external_id: object) -> int | None:
    """The number in an issue's id, ``GH-1239`` or ``#1239`` alike, else None."""
    found = re.search(r"(\d+)$", str(external_id or ""))
    return int(found.group(1)) if found else None


def record_issue(record: Record) -> int | None:
    """The issue a record names: its payload's ``external_id``, else its ``t-GH-N`` task id.

    The runner writes ``delivery.ended`` with the task id only, so a reader that
    looked at the payload alone never saw the delivery end (issue #1600).
    """
    payload = record.get("payload")
    external_id = payload.get("external_id") if isinstance(payload, dict) else None
    number = issue_number(external_id) if external_id else None
    if number is not None:
        return number
    task_id = record.get("task_id")
    if not task_id:
        return None
    found = re.fullmatch(r"t-GH-(\d+)", str(task_id))
    return int(found.group(1)) if found else None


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


class Fold(Protocol):
    """Figures kept from a list of records, which take in more records or start over."""

    def add(self, records: Iterable[Record]) -> object:
        """Take in more records."""

    def clear(self) -> None:
        """Forget every record taken in."""


class Follower:
    """Feeds a fold only the records a growing list gained since the last look (issue #5215).

    The list counts as grown when its first and last-seen records are the very
    objects seen before; any other list is folded again from the start.
    """

    def __init__(self, fold: Fold) -> None:
        """Follow for ``fold``, which has taken in nothing yet."""
        self.fold = fold
        self._seen: tuple[int, Record, Record] | None = None

    def catch_up(self, records: list[Record]) -> None:
        """Give the fold the records it has not seen."""
        start = self._start(records)
        if start == 0:
            self.fold.clear()
        self.fold.add(records[start:] if start else records)
        self._seen = (len(records), records[0], records[-1]) if records else None

    def _start(self, records: list[Record]) -> int:
        """Where the unseen records start: past the seen ones, or 0 for another list."""
        if self._seen is None or len(records) < self._seen[0]:
            return 0
        count, first, last = self._seen
        return count if records[0] is first and records[count - 1] is last else 0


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
        if kind in STARTS or kind in ENDS:
            number = record_issue(record)
            if number is not None:
                if kind in STARTS:
                    self.open[number] = record
                else:
                    self.open.pop(number, None)
        if _since(record, midnight):
            self.today.append(record)

    def read(self, now: datetime) -> list[Record]:
        """Today's records plus the start of each delivery still running, oldest first."""
        midnight = _midnight(now)
        self._turn_day(midnight)
        try:
            size = self.path.stat().st_size
        except OSError:
            self._restart()
            return []
        if size < self.offset:
            self._restart()  # the trace was rotated or cut short: read it again from the top
        if size > self.offset:
            self._take(self._whole_lines(size), midnight, _dates(midnight, now))
        return [*self._running(now), *self.today]

    def _turn_day(self, midnight: datetime) -> None:
        """Drop the records of a day that has ended since the last read."""
        if self.midnight is not None and midnight != self.midnight:
            self.today = [r for r in self.today if _since(r, midnight)]
        self.midnight = midnight

    def _whole_lines(self, size: int) -> list[bytes]:
        """The whole lines appended since the last read; a line still being written waits."""
        with self.path.open("rb") as handle:
            handle.seek(self.offset)
            chunk = handle.read(size - self.offset)
        end = chunk.rfind(b"\n") + 1
        self.offset += end
        return chunk[:end].splitlines()

    def _take(self, lines: list[bytes], midnight: datetime, dates: tuple[bytes, ...]) -> None:
        """Keep each line that parses to a record the screens may need."""
        for line in lines:
            record = _parse(line, dates)
            if record is not None:
                self._keep(record, midnight)

    def _running(self, now: datetime) -> list[Record]:
        """The start of each delivery still open, recent enough, and not already in today's."""
        midnight, since = _midnight(now), now - STALE_START
        return [r for r in self.open.values() if _since(r, since) and not _since(r, midnight)]


def _since(record: Record, moment: datetime) -> bool:
    """Whether a record carries a time at or after a moment."""
    found = _moment(record)
    return found is not None and found >= moment


def _may_matter(line: bytes, dates: tuple[bytes, ...]) -> bool:
    """Whether a line can be a delivery's start or end, or a record from today.

    Most of a long trace is older days; only lines that may matter are parsed.
    """
    if b"delivery." in line or b"loop.picked" in line:
        return True
    return any(d in line for d in dates)


def _parse(line: bytes, dates: tuple[bytes, ...]) -> Record | None:
    """The record one trace line holds, or None for a line that cannot matter or parse."""
    if not _may_matter(line, dates):
        return None
    try:
        record = json.loads(line)
    except json.JSONDecodeError, UnicodeDecodeError:
        return None
    return record if isinstance(record, dict) else None
