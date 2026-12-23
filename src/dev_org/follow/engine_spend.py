"""What the OpenCode deliveries spent today, summed from the trace (issue #2545).

OpenCode is paid by the token, so its spend is read from the day's
``session.usage`` events at the prices they carry. An event counts for
OpenCode when its attempt's ``session.started`` came from ``opencode``. A
record without tokens or prices adds nothing, and the day is the Oslo day.
"""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterable, Mapping

#: The day a spend cap counts over is the owner's day in Oslo.
OSLO = ZoneInfo("Europe/Oslo")


def oslo_day(at: datetime) -> str:
    """The Oslo date an instant falls on, as ``YYYY-MM-DD``."""
    return at.astimezone(OSLO).date().isoformat()


def _number(value: object) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def usage_cost(payload: Mapping[str, object]) -> Decimal:
    """One usage record's cost in dollars, or 0 when a figure is missing."""
    figures = [_number(payload.get(key)) for key in ("tokens_in", "tokens_out")]
    prices = [_number(payload.get(key)) for key in ("price_per_million_in", "price_per_million_out")]
    if None in figures or None in prices:
        return Decimal(0)
    total = sum(
        (f * p for f, p in zip(figures, prices, strict=True) if f is not None and p is not None), Decimal(0)
    )
    return total / Decimal(1_000_000)


def _event_day(event: Mapping[str, object]) -> str | None:
    try:
        return oslo_day(datetime.fromisoformat(str(event.get("occurred_at"))))
    except ValueError:
        return None


def opencode_spend(events: Iterable[Mapping[str, object]], day: str) -> float:
    """The dollars OpenCode deliveries spent on ``day`` (Oslo), from trace events."""
    opencode: set[object] = set()
    usage: list[Mapping[str, object]] = []
    for event in events:
        kind = event.get("event_type")
        if kind == "session.started" and event.get("source") == "opencode":
            opencode.add(event.get("attempt_id"))
        elif kind == "session.usage" and _event_day(event) == day:
            usage.append(event)
    spent = Decimal(0)
    for event in usage:
        payload = event.get("payload")
        if event.get("attempt_id") in opencode and isinstance(payload, dict):
            spent += usage_cost(payload)
    return float(round(spent, 4))


def read_events(path: pathlib.Path) -> list[dict[str, object]]:
    """Every readable trace event in ``path``; an unreadable file or line adds nothing."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    events: list[dict[str, object]] = []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


__all__ = ["OSLO", "opencode_spend", "oslo_day", "read_events", "usage_cost"]
