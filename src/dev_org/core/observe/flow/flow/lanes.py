"""Lane use, the best-day baseline and the supply side of a fall (issue #3629).

On 24 December merges fell slowly over a day while the lanes stood idle for
want of work: the groomer had stopped. The rate watch compared the last two
hours with the last 24, so the slow fall dragged its own baseline down, and it
looked only at drafts, so idle lanes were invisible. This module adds:

- :func:`lane_use`: busy lanes over configured lanes, from ``loop.picked`` to
  the delivery's end.
- :func:`best_day`: the best of the last seven days, a baseline a slow fall
  cannot drag down.
- :func:`skip_reasons`: why the loop's last pass left issues unpicked, grouped
  by count.
- :func:`with_supply`: the diagnosis with one supply-side finding added when
  the fall names the supply side.
"""

from __future__ import annotations

import dataclasses
from collections import Counter
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.diagnosis import Diagnosis, Finding

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

PICKED = "loop.picked"
SKIPPED = "loop.skipped"
ENDS = ("delivery.ended", "loop.delivered")
#: The trace events lane use and the skip reasons read.
EVENTS = (PICKED, SKIPPED, *ENDS)
#: Lane use is averaged over this last stretch.
LANE_WINDOW = timedelta(hours=1)
#: A pick with no recorded end counts as busy for at most this long.
LONGEST = timedelta(hours=3)
DAY = timedelta(hours=24)
DAYS = 7
#: Skips this close to the newest one belong to the same pass.
PASS_GAP = timedelta(minutes=10)
SUPPLY = "supply"
#: The finding kind of lanes standing idle for want of work.
SUPPLY_KIND = "lanes-idle"

Dated = tuple[datetime, "Mapping[str, object]"]


def _issue(record: Mapping[str, object]) -> str:
    return str(record.get("task_id") or "")


def _spans(dated: Iterable[Dated], end: datetime) -> list[tuple[datetime, datetime]]:
    """Each delivery's busy stretch, from its pick to its end, up to ``end``."""
    running: dict[str, datetime] = {}
    spans: list[tuple[datetime, datetime]] = []
    for at, record in sorted((d for d in dated if d[0] <= end), key=lambda d: d[0]):
        kind = record.get("event_type")
        if kind != PICKED and kind not in ENDS:
            continue
        begun = running.pop(_issue(record), None)
        if begun is not None:
            spans.append((begun, min(at, begun + LONGEST)))
        if kind == PICKED:
            running[_issue(record)] = at
    spans += [(begun, min(end, begun + LONGEST)) for begun in running.values()]
    return spans


def lane_use(dated: Sequence[Dated], *, start: datetime, end: datetime, lanes: int) -> float:
    """Busy lane time over configured lane time between ``start`` and ``end``."""
    seconds = (end - start).total_seconds()
    busy = sum(
        max(0.0, (min(stop, end) - max(begun, start)).total_seconds()) for begun, stop in _spans(dated, end)
    )
    return busy / (lanes * seconds)


def best_day(value: Callable[[datetime, datetime], float], now: datetime) -> float:
    """The highest ``value`` over each of the last seven 24-hour days."""
    return max(value(now - DAY * (k + 1), now - DAY * k) for k in range(DAYS))


def skip_reasons(dated: Sequence[Dated], now: datetime) -> tuple[tuple[str, int], ...]:
    """The last pass's skip reasons, one per issue, most common first."""
    skips = [(at, record) for at, record in dated if record.get("event_type") == SKIPPED and at <= now]
    if not skips:
        return ()
    newest = max(at for at, _record in skips)
    last = dict(_skip(record) for at, record in sorted(skips, key=lambda d: d[0]) if at >= newest - PASS_GAP)
    return tuple(Counter(last.values()).most_common())


def _skip(record: Mapping[str, object]) -> tuple[str, str]:
    """The skipped issue and the reason the loop gave."""
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return _issue(record), "None"
    return str(payload.get("external_id") or _issue(record)), str(payload.get("reason"))


def supply_finding(payload: Mapping[str, object]) -> Finding | None:
    """The finding a supply-side fall carries, or None for any other fall."""
    if payload.get("side") != SUPPLY:
        return None
    use = float(str(payload.get("lane_use") or 0.0))
    lanes = int(str(payload.get("lanes") or 0))
    reasons = payload.get("skip_reasons")
    idle_minutes = round((1 - use) * lanes * LANE_WINDOW.total_seconds() / 60)
    return Finding(
        kind=SUPPLY_KIND,
        summary=f"lanes stood idle: {use:.0%} of {lanes} lanes busy over the last hour",
        issues=(),
        attempts=(),
        evidence={"side": SUPPLY, "lane_use": use, "lanes": lanes, "skip_reasons": reasons or {}},
        minutes=idle_minutes,
    )


def with_supply(diagnosis: Diagnosis, payload: Mapping[str, object]) -> Diagnosis:
    """The diagnosis with the supply-side finding first, when the fall names it."""
    finding = supply_finding(payload)
    if finding is None:
        return diagnosis
    return dataclasses.replace(diagnosis, findings=(finding, *diagnosis.findings))


__all__ = [
    "EVENTS",
    "LANE_WINDOW",
    "SUPPLY",
    "SUPPLY_KIND",
    "best_day",
    "lane_use",
    "skip_reasons",
    "supply_finding",
    "with_supply",
]
