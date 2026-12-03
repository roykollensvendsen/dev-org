"""Flow measurement from the durable event log (epic #198).

Issue #265 contributes the CI/check-time measure: how long a task waits from
its ``task.waiting`` event (the CI wait condition) to the ``ci.result`` event
that resolves it. Issue #258 builds the rest of ``dev-org flow`` — queue
counts, lead time, parallelism, conflicts, and stuck work — on this same
read model.

Unknown is never zero: a log with no completed CI wait reports ``None`` for
every duration, not ``0``. A result that carries its own
``duration_seconds`` (a CI adapter that measured the check itself) is
preferred over the wait-to-result span, which also includes polling delay.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import median
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

    from dev_org.state.models import Event


@dataclass(frozen=True)
class CheckTime:
    """The measured CI waits: count and duration statistics, never guesses."""

    waits: int
    median_seconds: float | None
    p90_seconds: float | None
    latest_seconds: float | None


def _percentile(values: list[float], fraction: float) -> float:
    """The nearest-rank percentile of a non-empty sample."""
    ordered = sorted(values)
    index = max(0, math.ceil(fraction * len(ordered)) - 1)
    return ordered[index]


def _when(event: Event) -> tuple[datetime, datetime]:
    """A stable order for events: when it happened, then when it was recorded."""
    return (event.occurred_at, event.recorded_at)


def check_time(events: Iterable[Event]) -> CheckTime:
    """Measure each completed CI wait in the event log.

    A wait starts at a ``task.waiting`` whose ``wait_condition`` names CI and
    ends at the next ``ci.result`` for the same task. A result may carry an
    explicit ``duration_seconds``; otherwise the span between the two events
    is the measurement. Results with no matching wait are ignored, and a
    negative span (a clock moving backwards) is not evidence of a duration.
    """
    started: dict[str, datetime] = {}
    samples: list[tuple[datetime, float]] = []
    for event in sorted(events, key=_when):
        if event.task_id is None:
            continue
        if event.event_type == "task.waiting":
            condition = str(event.payload.get("wait_condition", ""))
            if condition.startswith("ci:"):
                started[event.task_id] = event.occurred_at
            continue
        if event.event_type != "ci.result":
            continue
        explicit = event.payload.get("duration_seconds")
        if isinstance(explicit, int | float) and not isinstance(explicit, bool):
            seconds = float(explicit)
        else:
            begin = started.pop(event.task_id, None)
            if begin is None:
                continue
            seconds = (event.occurred_at - begin).total_seconds()
        if seconds < 0:
            continue
        samples.append((event.occurred_at, seconds))
    if not samples:
        return CheckTime(waits=0, median_seconds=None, p90_seconds=None, latest_seconds=None)
    durations = [seconds for _, seconds in samples]
    latest = max(samples, key=lambda sample: sample[0])[1]
    return CheckTime(
        waits=len(durations),
        median_seconds=round(median(durations), 1),
        p90_seconds=round(_percentile(durations, 0.9), 1),
        latest_seconds=round(latest, 1),
    )


def flow_report(events: Iterable[Event]) -> dict[str, object]:
    """The flow facts this module owns, as a JSON-ready dictionary.

    Issue #258 extends this report with the remaining throughput fields.
    """
    measured = check_time(events)
    return {
        "check_time": {
            "waits": measured.waits,
            "median_seconds": measured.median_seconds,
            "p90_seconds": measured.p90_seconds,
            "latest_seconds": measured.latest_seconds,
        }
    }


__all__ = ["CheckTime", "check_time", "flow_report"]
