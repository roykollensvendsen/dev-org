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

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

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
_WANTED = ("pr.merged", "delivery.ended", DROPPED, RECOVERED)


@dataclass(frozen=True)
class FlowFigures:
    """The flow over the last two hours and the 24-hour baseline."""

    merges_per_hour: float
    draft_share: float | None
    baseline_merges_per_hour: float
    baseline_draft_share: float | None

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
        return slow or drafty

    @property
    def recovered(self) -> bool:
        """Clear of the line by a margin, so a value on it does not flip the state.

        Merges above 0.7 of the baseline and drafts under 0.4 of the attempts
        (no attempts counts as no drafts).
        """
        rate_back = self.merges_per_hour > self.baseline_merges_per_hour * RECOVER_RATE
        drafts_back = self.draft_share is None or self.draft_share < RECOVER_DRAFTS
        return rate_back and drafts_back

    def as_payload(self) -> dict[str, object]:
        """The figures as an event payload or a JSON document."""
        return {
            "merges_per_hour": round(self.merges_per_hour, 2),
            "draft_share": _rounded(self.draft_share),
            "baseline_merges_per_hour": round(self.baseline_merges_per_hour, 2),
            "baseline_draft_share": _rounded(self.baseline_draft_share),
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


def measure(records: Iterable[dict[str, object]], now: datetime) -> FlowFigures:
    """The flow figures at ``now`` from the trace's records."""
    dated = [(moment, record) for record in records if (moment := _moment(record)) is not None]
    baseline = [(m, r) for m, r in dated if now - BASELINE <= m <= now]
    recent = [(m, r) for m, r in baseline if now - RECENT <= m]
    rate, share = _window(recent, RECENT)
    base_rate, base_share = _window(baseline, BASELINE)
    return FlowFigures(rate, share, base_rate, base_share)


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
    ) -> None:
        """Bind the watch to the trace reader, the event sink and the clock."""
        self._read = read
        self._emit = emit
        self._now = now
        self._low_cycles = 0
        self._dropped: bool | None = None  # read from the trace on the first cycle

    def step(self) -> FlowFigures:
        """Measure this cycle and write ``flow.rate_dropped``/``recovered`` when due."""
        records = self._read()
        if self._dropped is None:  # a restarted loop keeps the alarm the trace holds
            self._dropped = last_alarm(records)
        figures = measure(records, self._now())
        self._low_cycles = self._low_cycles + 1 if figures.low else 0
        if not self._dropped and self._low_cycles >= LOW_CYCLES:
            self._dropped = True
            self._emit(DROPPED, figures.as_payload())
        elif self._dropped and figures.recovered:
            self._dropped = False
            self._emit(RECOVERED, figures.as_payload())
        return figures


def watched[Result](step: Callable[[], Result], watch: FlowWatch) -> Callable[[], Result]:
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
    """The figures and whether the rate is low, for ``dev-org status``."""
    records = read_flow_records(trace)
    figures = measure(records, now or datetime.now(UTC))
    return {**figures.as_payload(), "low": last_alarm(records)}


def status_lines(trace: Path, now: datetime | None = None) -> list[str]:
    """The FLOW row of ``dev-org status``."""
    flow = status_document(trace, now)
    share = "-" if flow["draft_share"] is None else f"{float(str(flow['draft_share'])):.0%}"
    state = "LOW" if flow["low"] else "ok"
    rates = f"{flow['merges_per_hour']} merges/h, {share} drafts over 2 h"
    return ["", f"FLOW {state}: {rates} (24 h baseline {flow['baseline_merges_per_hour']} merges/h)"]
