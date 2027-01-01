"""The flow hour by hour, and the work in progress it implies (issue #3376).

The number of lanes was set by guesswork. Little's law gives a reasoned
number: work in progress = throughput x lead time. This module measures both
sides per hour from the trace, so a reader can see whether lanes limit merges.

An issue starts at its first pick and is done when its pull request merges; a
retry in between starts nothing new, and a pick after the merge starts again.
The law holds for the mean lead time, so the implied number uses the mean; the
median is kept beside it because it says what a typical issue took. Merges the
trace has no record of are found by :mod:`.unrecorded`. An hour
with nothing to measure holds None, never 0. The module reads plain records
and knows no store, loop or gateway (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import fmean, median
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow import hourly, unrecorded

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from datetime import tzinfo

HOUR = timedelta(hours=1)
#: A delivery has 30 minutes; one that wrote no end was killed, and held its
#: lane no longer than this.
LONGEST_DELIVERY = timedelta(hours=1)

Record = dict[str, object]


@dataclass
class Span:
    """A stretch of time; without an end it is still going on."""

    start: datetime
    end: datetime | None = None

    def holds(self, moment: datetime) -> bool:
        """Whether the span covers ``moment``."""
        return self.start <= moment and (self.end is None or moment < self.end)


@dataclass(frozen=True)
class Merge:
    """One merged pull request, and how long its issue took when the trace knows."""

    at: datetime
    lead: timedelta | None


@dataclass(frozen=True)
class Pace:
    """What was measured over one stretch of time, an hour or the whole span."""

    start: datetime
    hours: float
    started: int
    merged: int
    waiting: int
    lead_median_s: float | None
    lead_mean_s: float | None
    load: float | None
    lanes_running: float

    @property
    def merged_per_hour(self) -> float:
        """The throughput."""
        return self.merged / self.hours

    @property
    def implied_wip(self) -> float | None:
        """Little's law: merges per hour times the mean lead time in hours."""
        if self.lead_mean_s is None:
            return None
        return self.merged_per_hour * self.lead_mean_s / HOUR.total_seconds()

    def as_document(self) -> dict[str, object]:
        """The figures as one JSON object."""
        return {
            "start": self.start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "hours": round(self.hours, 2),
            "issues_started": self.started,
            "prs_merged": self.merged,
            "prs_waiting": self.waiting,
            "lead_time_median_seconds": _rounded(self.lead_median_s, 0),
            "lead_time_mean_seconds": _rounded(self.lead_mean_s, 0),
            "load": _rounded(self.load, 2),
            "merged_per_hour": round(self.merged_per_hour, 2),
            "implied_work_in_progress": _rounded(self.implied_wip, 1),
            "lanes_running": round(self.lanes_running, 1),
        }


def _rounded(value: float | None, digits: int) -> float | None:
    return None if value is None else round(value, digits)


@dataclass
class _History:
    """What the trace says happened, replayed oldest record first."""

    starts: list[datetime] = field(default_factory=list)
    merges: list[Merge] = field(default_factory=list)
    loads: list[tuple[datetime, float]] = field(default_factory=list)
    lanes: list[Span] = field(default_factory=list)
    waits: list[Span] = field(default_factory=list)
    _since: dict[str, datetime] = field(default_factory=dict)
    _running: dict[str, Span] = field(default_factory=dict)
    _waiting: dict[str, Span] = field(default_factory=dict)
    _issue_of: dict[str, str] = field(default_factory=dict)
    _merged: set[str] = field(default_factory=set)

    def picked(self, at: datetime, record: Record) -> None:
        issue = _issue(record)
        self.ended(at, record)  # a second pick proves the first delivery is over
        self._running[issue] = Span(at)
        self.lanes.append(self._running[issue])
        if issue not in self._since:
            self._since[issue] = at
            self.starts.append(at)

    def ended(self, at: datetime, record: Record) -> None:
        lane = self._running.pop(_issue(record), None)
        if lane is not None:
            lane.end = min(at, lane.start + LONGEST_DELIVERY)

    def opened(self, at: datetime, record: Record) -> None:
        pr, issue = _pr(record), _issue(record)
        for older in [known for known, owner in self._issue_of.items() if owner == issue and known != pr]:
            self._stop_waiting(at, older)  # the new pull request replaces it
        self._issue_of[pr] = issue
        if _payload(record).get("draft"):
            self._stop_waiting(at, pr)  # a draft waits for its next attempt, not for a merge
        else:
            self.ready(at, record)

    def ready(self, at: datetime, record: Record) -> None:
        pr = _pr(record)
        if pr in self._waiting or pr in self._merged:
            return
        self._waiting[pr] = Span(at)
        self.waits.append(self._waiting[pr])

    def closed(self, at: datetime, record: Record) -> None:
        self._stop_waiting(at, _pr(record))

    def wait_dropped(self, at: datetime, record: Record) -> None:
        if _payload(record).get("reason") in ("closed", "merged"):
            self.closed(at, record)

    def released(self, at: datetime, record: Record) -> None:
        if _payload(record).get("closure") == "closed":
            self.closed(at, record)

    def merged(self, at: datetime, record: Record) -> None:
        pr = _pr(record)
        if pr in self._merged:
            return  # the merge pass may write the same merge again
        self._merged.add(pr)
        self._stop_waiting(at, pr)
        begun = self._since.pop(self._issue_of.get(pr, ""), None)
        self.merges.append(Merge(at, None if begun is None else at - begun))

    def measured(self, at: datetime, record: Record) -> None:
        steps = _payload(record).get("steps")
        for step in steps if isinstance(steps, list) else []:
            load = step.get("load_1m") if isinstance(step, dict) else None
            if isinstance(load, (int, float)):
                self.loads.append((at, float(load)))

    def _stop_waiting(self, at: datetime, pr: str) -> None:
        wait = self._waiting.pop(pr, None)
        if wait is not None:
            wait.end = at

    def close_silent_lanes(self) -> None:
        """End each delivery that never wrote an end at the longest one may last."""
        for lane in self._running.values():
            lane.end = lane.start + LONGEST_DELIVERY


_STEPS: dict[str, Callable[[_History, datetime, Record], None]] = {
    "loop.picked": _History.picked,
    "loop.delivered": _History.ended,
    "delivery.ended": _History.ended,
    "delivery.checks_measured": _History.measured,
    "pr.opened": _History.opened,
    "delivery.ready_on_ci": _History.ready,
    "pr.merged": _History.merged,
    "delivery.ci_wait_dropped": _History.wait_dropped,
    "delivery.partial_released": _History.released,
    "delivery.draft_closed": _History.closed,
    "merge.dead_draft_closed": _History.closed,
    "merge.superseded_closed": _History.closed,
    unrecorded.GONE: _History.closed,
}
#: The trace events the measure reads.
EVENTS = (*_STEPS, unrecorded.QUEUE_LOOK, unrecorded.ARMED)


def _payload(record: Record) -> Record:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


def _issue(record: Record) -> str:
    return str(record.get("task_id") or "")


def _pr(record: Record) -> str:
    return str(_payload(record).get("pr") or "")


def _when(dated: tuple[datetime, Record]) -> datetime:
    return dated[0]


def _replay(records: Iterable[Record], now: datetime) -> _History:
    known = [(at, record) for record in records if (at := hourly.occurred(record)) is not None and at <= now]
    known.sort(key=_when)
    history = _History()
    for at, record in sorted([*known, *unrecorded.unrecorded_ends(known)], key=_when):
        step = _STEPS.get(str(record.get("event_type")))
        if step is not None:
            step(history, at, record)
    history.close_silent_lanes()
    return history


def _overlap(span: Span, start: datetime, end: datetime) -> float:
    """Seconds of ``span`` that fall between ``start`` and ``end``."""
    until = end if span.end is None else min(span.end, end)
    return max(0.0, (until - max(span.start, start)).total_seconds())


def _lead_times(merges: list[Merge]) -> tuple[float | None, float | None]:
    """The median and the mean lead time in seconds, None when no merge has a known start."""
    leads = [merge.lead.total_seconds() for merge in merges if merge.lead is not None]
    return (median(leads), fmean(leads)) if leads else (None, None)


def _mean_load(history: _History, start: datetime, end: datetime) -> float | None:
    """The mean load the checks met between two moments, None when none ran."""
    loads = [load for at, load in history.loads if start <= at < end]
    return fmean(loads) if loads else None


def _between(history: _History, start: datetime, end: datetime) -> Pace:
    """The figures from ``start`` up to ``end``; waiting is counted at the end."""
    merges = [merge for merge in history.merges if start <= merge.at < end]
    lead_median, lead_mean = _lead_times(merges)
    seconds = (end - start).total_seconds()
    return Pace(
        start=start,
        hours=seconds / HOUR.total_seconds(),
        started=sum(start <= at < end for at in history.starts),
        merged=len(merges),
        waiting=sum(wait.holds(end) for wait in history.waits),
        lead_median_s=lead_median,
        lead_mean_s=lead_mean,
        load=_mean_load(history, start, end),
        lanes_running=sum(_overlap(lane, start, end) for lane in history.lanes) / seconds,
    )


def measure(
    records: Iterable[Record], *, since: datetime, now: datetime, zone: tzinfo | None = None
) -> tuple[list[Pace], Pace]:
    """Each hour from ``since`` to ``now`` on the local clock, and the whole span.

    ``records`` must reach back before ``since``, or an issue started earlier
    has no known lead time. The first and last hour may be cut short; their
    rates are per hour of what was measured. ``since`` must be before ``now``.
    """
    history = _replay(records, now)
    grid = [row.start for row in hourly.buckets([], since=since, now=now, width=HOUR, zone=zone)]
    cuts = [(max(start, since), min(start + HOUR, now)) for start in grid]
    rows = [_between(history, start, end) for start, end in cuts if start < end]
    return rows, _between(history, since, now)


__all__ = ["EVENTS", "Pace", "measure"]
