"""The loop notices when its merge rate falls (t-GH-1147).

On 16 December the merges fell from 4-5 an hour to 1-2 an hour and nobody
noticed for hours. Dev-org already records every merge (``pr.merged``) and
every attempt's end (``delivery.ended``, with ``draft`` in its payload) in
the trace, so it can see such a fall itself:

- :func:`measure` counts, over the last two hours and over the last 24 hours
  (the baseline), the merges per hour and the share of attempts that ended
  as drafts.
- :class:`FlowWatch` runs once per loop cycle. Two low cycles in a row write
  one ``flow.rate_dropped`` event; the first cycle clear of the line by a
  margin after that writes one ``flow.rate_recovered``. A single low cycle
  writes nothing.

The module only reads what is recorded and never changes a check to raise
the rate. It knows plain callables and records, never the loop or a gateway
(ADR-DEV-012).
"""

from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Protocol

from dev_org.core.observe.flow.flow import lanes as lane_measure
from dev_org.foundation.state.trace_records.trace import records_of

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path

RECENT = timedelta(hours=2)
BASELINE = timedelta(hours=24)
DROPPED = "flow.rate_dropped"
RECOVERED = "flow.rate_recovered"
#: How many low cycles in a row it takes before the fall is reported.
LOW_CYCLES = 2
#: "Under half the baseline" and "over half the attempts" (AC2).
HALF = 0.5
#: A recovery needs merges back above this share of the baseline (t-GH-1166).
RECOVER_RATE = 0.7
#: ... and drafts back under this share of the attempts (t-GH-1166).
RECOVER_DRAFTS = 0.4
#: Lane use back above this share of the configured lanes (issue #3629).
RECOVER_LANES = 0.6
_WANTED = ("pr.merged", DROPPED, RECOVERED, *lane_measure.EVENTS)
#: What the status line's figures read: no lanes, so no picks or skips. ``dev-org status`` asks
#: for these in its own first read of the trace, so the trace is scanned once (issue #6750).
FLOW_KINDS = ("pr.merged", "delivery.ended", DROPPED, RECOVERED)


@dataclass(frozen=True)
class FlowFigures:
    """The flow over the last two hours and the 24-hour baseline."""

    merges_per_hour: float
    draft_share: float | None
    baseline_merges_per_hour: float
    baseline_draft_share: float | None
    #: Busy lanes over configured lanes in the last hour; None when no lanes are known.
    lane_use: float | None = None
    baseline_lane_use: float | None = None
    lanes: int = 0
    #: The last pass's skip reasons and how many issues each held back.
    skip_reasons: tuple[tuple[str, int], ...] = ()

    @property
    def supply_low(self) -> bool:
        """Under half the configured lanes busy over the last hour (issue #3629)."""
        return self.lane_use is not None and self.lane_use < HALF

    @property
    def low(self) -> bool:
        """Merges under half the baseline, or drafts over half while merges trail it.

        A draft share over half counts only when merges are also below the
        baseline: on 16 December a share of 0.52 beside 3.5 merges an hour
        (baseline 2.4) was reported as a fall (t-GH-1166).
        """
        base = self.baseline_merges_per_hour
        slow = base > 0 and self.merges_per_hour < base * HALF
        behind = self.merges_per_hour < base
        drafty = behind and self.draft_share is not None and self.draft_share > HALF
        return slow or drafty or self.supply_low

    @property
    def recovered(self) -> bool:
        """Clear of the line by a margin, so a value on it does not flip the state.

        Merges above 0.7 of the baseline and drafts under 0.4 of the attempts
        (no attempts counts as no drafts).
        """
        rate_back = self.merges_per_hour > self.baseline_merges_per_hour * RECOVER_RATE
        drafts_back = self.draft_share is None or self.draft_share < RECOVER_DRAFTS
        lanes_back = self.lane_use is None or self.lane_use > RECOVER_LANES
        return rate_back and drafts_back and lanes_back

    def as_payload(self) -> dict[str, object]:
        """The figures as an event payload or a JSON document."""
        payload: dict[str, object] = {
            "merges_per_hour": round(self.merges_per_hour, 2),
            "draft_share": _rounded(self.draft_share),
            "baseline_merges_per_hour": round(self.baseline_merges_per_hour, 2),
            "baseline_draft_share": _rounded(self.baseline_draft_share),
        }
        if self.lane_use is None:
            return payload
        return {**payload, **self._lane_payload()}

    def _lane_payload(self) -> dict[str, object]:
        """Lane use, and the side of the flow a fall is on (issue #3629)."""
        return {
            "side": lane_measure.SUPPLY if self.supply_low else "merge",
            "lane_use": _rounded(self.lane_use),
            "baseline_lane_use": _rounded(self.baseline_lane_use),
            "lanes": self.lanes,
            "skip_reasons": dict(self.skip_reasons),
        }


def _rounded(share: float | None) -> float | None:
    return None if share is None else round(share, 2)


def _moment(record: dict[str, object]) -> datetime | None:
    raw = record.get("occurred_at")
    if not isinstance(raw, str):
        return None
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _window(records: list[tuple[datetime, dict[str, object]]], span: timedelta) -> tuple[float, float | None]:
    merges = attempts = drafts = 0
    for _moment_at, record in records:
        kind = record.get("event_type")
        if kind == "pr.merged":
            merges += 1
        elif kind == "delivery.ended":
            attempts += 1
            payload = record.get("payload")
            drafts += bool(isinstance(payload, dict) and payload.get("draft"))
    hours = span.total_seconds() / 3600
    return merges / hours, (drafts / attempts if attempts else None)


def _merges_per_hour(
    dated: list[tuple[datetime, dict[str, object]]],
) -> Callable[[datetime, datetime], float]:
    """Merges per hour between two moments, for the best-day baseline."""

    def rate(start: datetime, end: datetime) -> float:
        merges = sum(start <= m <= end for m, r in dated if r.get("event_type") == "pr.merged")
        return merges / ((end - start).total_seconds() / 3600)

    return rate


def measure(records: Iterable[dict[str, object]], now: datetime, lanes: int = 0) -> FlowFigures:
    """The flow figures at ``now`` from the trace's records.

    The merge baseline is the best of the last seven days, so a fall that
    takes a day cannot drag it down (issue #3629). With ``lanes`` configured
    lanes, the figures also hold lane use over the last hour.
    """
    dated = [(moment, record) for record in records if (moment := _moment(record)) is not None]
    baseline = [(m, r) for m, r in dated if now - BASELINE <= m <= now]
    recent = [(m, r) for m, r in baseline if now - RECENT <= m]
    rate, share = _window(recent, RECENT)
    base_rate, base_share = _window(baseline, BASELINE)
    best = max(base_rate, lane_measure.best_day(_merges_per_hour(dated), now))
    figures = FlowFigures(rate, share, best, base_share)
    if lanes <= 0:
        return figures
    return _with_lanes(figures, dated, now, lanes)


def _with_lanes(
    figures: FlowFigures, dated: list[tuple[datetime, dict[str, object]]], now: datetime, lanes: int
) -> FlowFigures:
    """The figures with lane use, its best-day baseline and the last skip reasons."""
    known = list(dated)

    def use(start: datetime, end: datetime) -> float:
        return lane_measure.lane_use(known, start=start, end=end, lanes=lanes)

    return dataclasses.replace(
        figures,
        lane_use=use(now - lane_measure.LANE_WINDOW, now),
        baseline_lane_use=lane_measure.best_day(use, now),
        lanes=lanes,
        skip_reasons=lane_measure.skip_reasons(known, now),
    )


def last_alarm(records: Iterable[dict[str, object]]) -> bool:
    """Whether the newest flow event in the records says the rate is low."""
    dropped = False
    for record in records:
        kind = record.get("event_type")
        if kind in (DROPPED, RECOVERED):
            dropped = kind == DROPPED
    return dropped


def read_flow_records(trace: Path, wanted: tuple[str, ...] = _WANTED) -> list[dict[str, object]]:
    """The trace records of the ``wanted`` kinds; an unreadable trace is empty.

    Lines are filtered as text before they are parsed, so the long trace is
    read once without decoding every line.
    """
    found: list[dict[str, object]] = []
    try:
        with trace.open(encoding="utf-8") as handle:
            for line in handle:
                if not any(kind in line for kind in wanted):
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict) and record.get("event_type") in wanted:
                    found.append(record)
    except OSError:
        return []
    return found


class FlowWatch:
    """Once per cycle: measure the flow and report a fall and a recovery once each."""

    def __init__(
        self,
        read: Callable[[], list[dict[str, object]]],
        emit: Callable[[str, dict[str, object]], None],
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        lanes: int = 0,
    ) -> None:
        """Bind the watch to the trace reader, the event sink, the clock and the lane count."""
        self._read = read
        self._lanes = lanes
        self._emit = emit
        self._now = now
        self._low_cycles = 0
        self._dropped: bool | None = None  # read from the trace on the first cycle

    def step(self) -> FlowFigures:
        """Measure this cycle and write ``flow.rate_dropped``/``recovered`` when due."""
        records = self._read()
        if self._dropped is None:  # a restarted loop keeps the alarm the trace holds
            self._dropped = last_alarm(records)
        figures = measure(records, self._now(), self._lanes) if self._lanes else measure(records, self._now())
        self._low_cycles = self._low_cycles + 1 if figures.low else 0
        if not self._dropped and self._low_cycles >= LOW_CYCLES:
            self._dropped = True
            self._emit(DROPPED, figures.as_payload())
        elif self._dropped and figures.recovered:
            self._dropped = False
            self._emit(RECOVERED, figures.as_payload())
        return figures


class Watch(Protocol):
    """A per-cycle watch: the flow watch, or the hold of a failing split (issue #3638)."""

    def step(self) -> object:
        """Run one cycle of the watch."""
        ...


def watched[Result](step: Callable[[], Result], watch: Watch) -> Callable[[], Result]:
    """Run ``step`` and then the flow watch, best-effort, as one per-cycle step."""

    def run() -> Result:
        result = step()
        try:
            watch.step()
        except OSError, ValueError, TypeError:  # the flow watch is a report, never a loop failure
            return result
        return result

    return run


def status_document(trace: Path, now: datetime | None = None) -> dict[str, object]:
    """The figures and whether the rate is low, for ``dev-org status``.

    Without lanes the figures need only merges, delivery ends and the alarms,
    so the trace's index finds those few lines; the skipped picks, most of the
    trace, are never parsed (issue #6750).
    """
    records = [r for r in records_of(trace, FLOW_KINDS) if r.get("event_type") in FLOW_KINDS]
    figures = measure(records, now or datetime.now(UTC))
    return {**figures.as_payload(), "low": last_alarm(records)}


def status_lines(trace: Path, now: datetime | None = None) -> list[str]:
    """The FLOW row of ``dev-org status``."""
    flow = status_document(trace, now)
    share = "-" if flow["draft_share"] is None else f"{float(str(flow['draft_share'])):.0%}"
    state = "LOW" if flow["low"] else "ok"
    rates = f"{flow['merges_per_hour']} merges/h, {share} drafts over 2 h"
    return ["", f"FLOW {state}: {rates} (24 h baseline {flow['baseline_merges_per_hour']} merges/h)"]
