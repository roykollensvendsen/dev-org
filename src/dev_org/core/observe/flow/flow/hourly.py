"""The flow, bucket by bucket: merges and attempt ends per hour (t-GH-1157).

``dev-org flow`` reports totals over one window, so a fall over a few hours,
and a recovery after a fix, cannot be seen in it. This module cuts the
trace's ``pr.merged`` and ``delivery.ended`` records into buckets of equal
width (an hour or half an hour) and draws one row per bucket in the
operator's local time, with a plain-text bar, so the rise and fall shows at
a glance in any terminal. Labelled marks put a line at a moment, such as the
time a fix landed.

An attempt's end is read from its recorded outcome, never from the words of
its end message: ``draft`` true is a draft, an opened pull request that is
not a draft is ready, anything else is another end. The module reads plain
records and knows no store, loop or gateway (ADR-DEV-012).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The widest bar, in characters; a busier bucket is scaled down to it.
BAR_WIDTH = 40
_BUCKET = re.compile(r"^\s*(\d+)\s*([mh])\s*$")
_ZONED_CLOCK = re.compile(r"^(\d{2}):(\d{2})(?::(\d{2}))?(Z|[+-]\d{2}:\d{2})$")
_LAST_HOUR = 23
_LAST_MINUTE = 59


@dataclass(frozen=True)
class Bucket:
    """One bucket of the chart: its start and what happened in it."""

    start: datetime
    merged: int = 0
    ready: int = 0
    draft: int = 0
    other: int = 0


@dataclass(frozen=True)
class Mark:
    """A labelled moment drawn as a line between the buckets."""

    at: datetime
    label: str


def parse_bucket(text: str | None) -> timedelta | None:
    """``30m`` or ``1h`` (any whole minutes or hours) as a width, or None."""
    found = _BUCKET.match(text or "")
    if found is None:
        return None
    amount = int(found.group(1))
    if amount <= 0:
        return None
    return timedelta(minutes=amount) if found.group(2) == "m" else timedelta(hours=amount)


def zoned_clock(text: str, *, now: datetime) -> datetime | None:
    """``HH:MM`` with ``Z`` or ``+HH:MM``: that clock time in the named zone, or None.

    The moment is the latest one with that clock time not after ``now``, as a
    bare clock time is today or yesterday. A bare time is not read here: the
    caller reads it in the operator's local time, the zone the rows are in.
    """
    found = _ZONED_CLOCK.match(text.strip())
    if found is None:
        return None
    hour, minute, second = int(found[1]), int(found[2]), int(found[3] or 0)
    if hour > _LAST_HOUR or max(minute, second) > _LAST_MINUTE:
        return None
    named = found[4]
    sign = -1 if named[0] == "-" else 1
    zone = UTC if named == "Z" else timezone(sign * timedelta(hours=int(named[1:3]), minutes=int(named[4:6])))
    there = now.astimezone(zone)
    moment = there.replace(hour=hour, minute=minute, second=second, microsecond=0)
    return moment - timedelta(days=1) if moment > there else moment


def occurred(record: dict[str, object]) -> datetime | None:
    """When a trace record happened, or None when it does not say."""
    raw = record.get("occurred_at")
    if not isinstance(raw, str):
        return None
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def outcome(record: dict[str, object]) -> str | None:
    """``merged``, ``ready``, ``draft`` or ``other`` for a record, else None."""
    kind = record.get("event_type")
    if kind == "pr.merged":
        return "merged"
    if kind != "delivery.ended":
        return None
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return "other"
    if payload.get("draft") is True:
        return "draft"
    if payload.get("pr_opened") is True or payload.get("pr") not in (None, ""):
        return "ready"
    return "other"


def _floor(moment: datetime, width: timedelta, zone: tzinfo | None) -> datetime:
    """The start of the bucket holding ``moment``, on the local clock's grid."""
    local = moment.astimezone(zone)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    step = int(width.total_seconds())
    into = int((local - midnight).total_seconds()) // step * step
    return (midnight + timedelta(seconds=into)).astimezone(UTC)


def buckets(
    records: Iterable[dict[str, object]],
    *,
    since: datetime,
    now: datetime,
    width: timedelta,
    zone: tzinfo | None = None,
) -> list[Bucket]:
    """The buckets from ``since`` to ``now``, every one present, empty or not."""
    counts: dict[datetime, dict[str, int]] = {}
    start = _floor(since, width, zone)
    cursor = start
    while cursor <= now:
        counts[cursor] = {"merged": 0, "ready": 0, "draft": 0, "other": 0}
        cursor += width
    for record in records:
        moment = occurred(record)
        kind = outcome(record)
        if moment is None or kind is None or not since <= moment <= now:
            continue
        slot = counts.get(_floor(moment, width, zone))
        if slot is not None:
            slot[kind] += 1
    return [Bucket(at, **row) for at, row in counts.items()]


def _label(start: datetime, previous: datetime | None, zone: tzinfo | None) -> str:
    """``HH:MM``, with the day in front on the first row and at each new day."""
    local = start.astimezone(zone)
    if previous is None or previous.astimezone(zone).date() != local.date():
        return local.strftime("%d.%m %H:%M")
    return local.strftime("%H:%M")


def labels(rows: list[Bucket], zone: tzinfo | None = None) -> list[str]:
    """The local-time label of each bucket, the day shown where it changes."""
    previous: datetime | None = None
    found: list[str] = []
    for row in rows:
        found.append(_label(row.start, previous, zone))
        previous = row.start
    return found


def _bar(row: Bucket, scale: float) -> str:
    """``#`` per merge, then ``d`` per draft, scaled down when the chart is busy."""
    return "#" * round(row.merged * scale) + "d" * round(row.draft * scale)


def render(
    rows: list[Bucket],
    marks: list[Mark] | None = None,
    zone: tzinfo | None = None,
) -> list[str]:
    """The chart's lines: a header, one row per bucket, and the marks between."""
    names = labels(rows, zone)
    width = max([len("time"), *(len(name) for name in names)])
    widest = max([1, *(row.merged + row.draft for row in rows)])
    scale = min(1.0, BAR_WIDTH / widest)
    lines = [f"{'time':<{width}}  merged  ready  draft  other"]
    pending = sorted(marks or [], key=lambda mark: mark.at)
    for name, row in zip(names, rows, strict=True):
        while pending and pending[0].at <= row.start:
            lines.append(_mark_line(pending.pop(0), zone))
        counts = f"{row.merged:>6}  {row.ready:>5}  {row.draft:>5}  {row.other:>5}"
        lines.append(f"{name:<{width}}  {counts}  {_bar(row, scale)}".rstrip())
    lines.extend(_mark_line(mark, zone) for mark in pending)
    lines.append("bar: # merged, d draft")
    return lines


def _mark_line(mark: Mark, zone: tzinfo | None) -> str:
    return f"---- {mark.at.astimezone(zone).strftime('%H:%M')} {mark.label} ----"


def document(
    rows: list[Bucket], marks: list[Mark], width: timedelta, zone: tzinfo | None = None
) -> dict[str, object]:
    """The buckets and marks as the ``hourly`` part of a ``dev-org.flow.v1`` document."""
    names = labels(rows, zone)
    return {
        "bucket_seconds": int(width.total_seconds()),
        "buckets": [
            {
                "start": row.start.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "label": name,
                "merged": row.merged,
                "ready": row.ready,
                "draft": row.draft,
                "other": row.other,
            }
            for name, row in zip(names, rows, strict=True)
        ],
        "marks": [
            {"at": mark.at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "label": mark.label}
            for mark in sorted(marks, key=lambda mark: mark.at)
        ],
    }


__all__ = [
    "Bucket",
    "Mark",
    "buckets",
    "document",
    "labels",
    "occurred",
    "outcome",
    "parse_bucket",
    "render",
    "zoned_clock",
]
