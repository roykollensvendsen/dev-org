"""Time spent in checks, for the Stats tab's charts 5 and 7 (issue #1456, TUI-9).

The local checks inside a delivery come from the trace's
``delivery.checks_measured`` events; CI comes from the workflow runs GitHub
listed. Each time block gets the median minutes of both and the number of CI
runs that failed. A delivery's time is split into four parts that add up to
the whole: the engine writing, the local checks, CI on GitHub, and the wait
after CI until the merge. Nothing here reads a file or asks GitHub.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

CHECKS_EVENT = "delivery.checks_measured"
#: The workflow whose runs are CI's time: from its start to the aggregate result.
CHECKS_WORKFLOW = "checks"
FAILED = frozenset({"failure", "timed_out", "startup_failure"})
#: Runs that never reached a result; their short time is not how long CI takes.
UNFINISHED = frozenset({"cancelled", "skipped", "neutral", "stale"})

Event = dict[str, object]


def _when(text: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text))
    except ValueError:
        return None


def _median(values: list[float]) -> float:
    return round(statistics.median(values), 1) if values else 0.0


@dataclass(frozen=True)
class Run:
    """One finished CI run: its branch, when it started and ended, and whether it failed."""

    branch: str
    started: datetime
    ended: datetime
    failed: bool
    cancelled: bool = False

    @property
    def minutes(self) -> float:
        """How long the run took."""
        return max(0.0, (self.ended - self.started).total_seconds() / 60)


def ci_runs(raw: Iterable[dict[str, object]]) -> list[Run]:
    """The finished runs of the ``checks`` workflow among those ``gh run list`` printed."""
    out = []
    for r in raw:
        started = _when(r.get("startedAt") or r.get("createdAt"))
        ended = _when(r.get("updatedAt"))
        if started is None or ended is None or r.get("status") != "completed":
            continue
        if r.get("workflowName", CHECKS_WORKFLOW) != CHECKS_WORKFLOW:
            continue
        conclusion = r.get("conclusion")
        branch = str(r.get("headBranch", ""))
        out.append(Run(branch, started, ended, conclusion in FAILED, conclusion in UNFINISHED))
    return out


def local_checks(events: Iterable[Event]) -> list[tuple[str, datetime, float]]:
    """Each measured local check: its task, when it was measured, and its minutes."""
    out = []
    for e in events:
        payload = e.get("payload")
        seconds = payload.get("checks_time_s") if isinstance(payload, dict) else None
        when = _when(e.get("occurred_at"))
        if e.get("event_type") == CHECKS_EVENT and isinstance(seconds, int) and when is not None:
            out.append((str(e.get("task_id")), when, seconds / 60))
    return out


def checks(
    events: list[Event], runs: list[Run], start: datetime, hours: int, block: int
) -> dict[str, object]:
    """Per time block the median minutes of the local checks and of CI, and the CI runs that failed."""
    local = local_checks(events)
    local_min: list[float] = []
    ci_min: list[float] = []
    ci_count: list[int] = []
    ci_failed: list[int] = []
    for b in range(0, hours, block):
        lo, hi = start + timedelta(hours=b), start + timedelta(hours=b + block)
        here = [r for r in runs if lo <= r.ended < hi]
        local_min.append(_median([m for _, t, m in local if lo <= t < hi]))
        ci_min.append(_median([r.minutes for r in here if not r.cancelled]))
        ci_count.append(len(here))
        ci_failed.append(sum(1 for r in here if r.failed))
    return {
        "block": block,
        "local_min": local_min,
        "ci_min": ci_min,
        "ci_runs": ci_count,
        "ci_failed": ci_failed,
    }


@dataclass(frozen=True)
class Split:
    """One delivery's minutes from the pick to the merge, in four parts that add up to the whole."""

    engine: float
    local: float
    ci: float
    wait: float

    @property
    def total(self) -> float:
        """The delivery's whole time."""
        return self.engine + self.local + self.ci + self.wait


def split(picked: datetime, opened: datetime, merged: datetime, local_min: float, ci: list[Run]) -> Split:
    """Split a delivery: checks come out of the time before the PR, CI out of the time after it.

    CI counts the runs on the PR's branch that ended between its opening and
    its merge, each clipped to that span, and never more than the span itself.
    """
    before = max(0.0, (opened - picked).total_seconds() / 60)
    after = max(0.0, (merged - opened).total_seconds() / 60)
    local = min(local_min, before)
    in_ci = 0.0
    for r in ci:
        lo, hi = max(r.started, opened), min(r.ended, merged)
        if hi > lo:
            in_ci += (hi - lo).total_seconds() / 60
    in_ci = min(in_ci, after)
    return Split(before - local, local, in_ci, after - in_ci)


#: Each task's measured local checks, in trace order: when, and the minutes.
LocalIndex = dict[str, list[tuple[datetime, float]]]


def local_index(events: Iterable[Event]) -> LocalIndex:
    """The local checks read once and filed by task, so each delivery looks up only its own."""
    out: LocalIndex = {}
    for task, when, minutes in local_checks(events):
        out.setdefault(task, []).append((when, minutes))
    return out


def local_minutes(local: LocalIndex, task: str, picked: datetime, opened: datetime) -> float:
    """The newest local check of ``task`` measured between its pick and its PR."""
    got = [m for when, m in local.get(task, ()) if picked <= when <= opened]
    return got[-1] if got else 0.0
