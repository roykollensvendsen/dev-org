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
from datetime import UTC, datetime
from statistics import median
from typing import TYPE_CHECKING, Protocol, TypedDict

from dev_org.core.observe.flow.flow import issue_cost

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.foundation.state.models import Attempt, CiWaitCondition, Event, Task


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


def _note_ci_wait(event: Event, started: dict[str, datetime]) -> None:
    """Remember when a task began waiting, if the wait names CI."""
    condition = str(event.payload.get("wait_condition", ""))
    if condition.startswith("ci:") and event.task_id is not None:
        started[event.task_id] = event.occurred_at


def _ci_wait_seconds(event: Event, started: dict[str, datetime]) -> float | None:
    """A ``ci.result``'s measured duration, or ``None`` when no wait matches it."""
    explicit = event.payload.get("duration_seconds")
    if isinstance(explicit, int | float) and not isinstance(explicit, bool):
        return float(explicit)
    begin = started.pop(str(event.task_id), None)
    if begin is None:
        return None
    return (event.occurred_at - begin).total_seconds()


def _ci_samples(events: Iterable[Event]) -> list[tuple[datetime, float]]:
    """Each completed CI wait as ``(result time, seconds)``, in log order."""
    started: dict[str, datetime] = {}
    samples: list[tuple[datetime, float]] = []
    for event in sorted(events, key=_when):
        if event.task_id is None:
            continue
        if event.event_type == "task.waiting":
            _note_ci_wait(event, started)
            continue
        if event.event_type != "ci.result":
            continue
        seconds = _ci_wait_seconds(event, started)
        if seconds is None or seconds < 0:
            continue
        samples.append((event.occurred_at, seconds))
    return samples


def check_time(events: Iterable[Event]) -> CheckTime:
    """Measure each completed CI wait in the event log.

    A wait starts at a ``task.waiting`` whose ``wait_condition`` names CI and
    ends at the next ``ci.result`` for the same task. A result may carry an
    explicit ``duration_seconds``; otherwise the span between the two events
    is the measurement. Results with no matching wait are ignored, and a
    negative span (a clock moving backwards) is not evidence of a duration.
    """
    samples = _ci_samples(events)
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


#: Attempt statuses that count as actively running for the live parallelism
#: figure ("running" is an active session; "waiting" is on CI or a wait).
_ACTIVE_ATTEMPT_STATUSES = ("running", "waiting")

#: The task statuses the queue report buckets by, in the order shown.
_QUEUE_STATUS_RANK = (
    "Ready",
    "In progress",
    "Waiting",
    "Ready for reprocessing",
    "Completed",
    "Paused or ended",
)


def _is_conflict(event: Event) -> bool:
    """Whether a durable event marks a conflict (this module's only convention)."""
    etype = str(event.event_type).lower()
    if "conflict" in etype:
        return True
    payload = event.payload if isinstance(event.payload, dict) else {}
    return bool(payload.get("conflict"))


class FlowRecords(Protocol):
    """The records the flow figures are counted from; the figures save nothing."""

    def all_tasks(self) -> list[Task]:
        """Return every task, in no guaranteed order."""
        ...

    def attempts_for_task(self, task_id: str) -> list[Attempt]:
        """Return every attempt recorded for a task, oldest first."""
        ...

    def all_events(self) -> list[Event]:
        """Return every event in the log, oldest first."""
        ...

    def get_wait_condition(self, task_id: str) -> CiWaitCondition | None:
        """Return the stored wait condition for a task, or None."""
        ...


class FlowView:
    """A read-only, deterministic throughput report from the durable log.

    Binds to the records it reads (``FlowRecords``) and an injectable clock, the
    same way ``WorkView`` does, so the report reads whatever the durable store
    holds (section 8.3, issue #90) without knowing how it is persisted.
    """

    def __init__(self, *, store: FlowRecords, now: datetime | None = None) -> None:
        """Bind the view to the records it reads and a clock (injectable)."""
        self.store = store
        self._now = now or datetime.now(UTC)

    def report(self, since: datetime | None = None) -> dict[str, object]:
        """The full throughput report, ready for ``--json``.

        Every measure is derived in :meth:`report` from the store's tasks,
        attempts, wait conditions, and events, so the JSON is exactly the
        numbers the human summary reads and the tests pin down on a fixed set.
        ``since`` bounds the ``merged`` count (the pull requests merged in the
        period); without it every ``pr.merged`` up to ``now`` counts, which is
        what the fixed-store tests pin down.
        """
        tasks = self.store.all_tasks()
        attempts = [a for t in tasks for a in self.store.attempts_for_task(t.id)]
        events = self.store.all_events()
        conditions = [c for t in tasks if (c := self.store.get_wait_condition(t.id)) is not None]
        return {
            "queue": self._queue(tasks),
            "parallelism": self._parallelism(attempts),
            "lead_time_seconds": self._lead_time(tasks, attempts),
            "conflicts": self._conflicts(events),
            "ci": self._ci_waits(conditions, events),
            "stuck": self._stuck(conditions),
            "delivery": self._delivery_work(events),
            "merged": self._merged(events, since),
            "cost": issue_cost.measure(events, since, self._now),
            "basis": (
                "stored tasks, attempts, wait conditions, and the append-only event "
                "log; a measure with no data is unknown, never zero"
            ),
        }

    def stages(self, since: datetime) -> dict[str, object]:
        """The CLI-R50 ``--stages`` report, read from the log alone.

        One row per stage of ``_STAGES`` gives the median time an issue spent
        in it over the period ``[since, now]``, how many are in it now, and
        the oldest of them. ``merged`` is the number of pull requests merged
        in the period. A stage no issue passed in the period reports a median
        of ``None`` (unknown), never zero (CLI-R50). ``ready`` has no recorded
        entry event out of scope for t-GH-750, so its median is always unknown.
        """
        entries = _stage_entries(self.store.all_events())
        rows: dict[str, _StageTotals] = {
            key: {"dwells": [], "count_now": 0, "oldest_id": None, "oldest_at": None}
            for key, _label, _types in _STAGES
        }
        for task_id, timeline in entries.items():
            self._add_dwells(rows, timeline, since)
            self._count_now(rows, task_id, timeline[-1])
        external = {task.id: task.external_id or task.id for task in self.store.all_tasks()}
        stages_list = [self._stage_row(key, label, rows[key], external) for key, label, _types in _STAGES]
        return {
            "period": since,
            "merged": self._merged(self.store.all_events(), since),
            "stages": stages_list,
        }

    def _add_dwells(
        self, rows: dict[str, _StageTotals], timeline: list[tuple[datetime, str]], since: datetime
    ) -> None:
        """Add each finished stay of one timeline that ended in ``[since, now]``."""
        for index, (entered, stage) in enumerate(timeline[:-1]):
            left = timeline[index + 1][0]
            dwell = (left - entered).total_seconds()
            if dwell < 0:
                continue  # a clock moving backwards is not a stay
            if since <= left <= self._now:
                rows[stage]["dwells"].append(dwell)

    def _count_now(self, rows: dict[str, _StageTotals], task_id: str, last: tuple[datetime, str]) -> None:
        """Count an issue in the stage it sits in now, and keep the oldest."""
        entered, stage = last
        if stage in _TERMINAL_STAGES or entered > self._now:
            return  # the issue left the flow here, or entered after now
        row = rows[stage]
        row["count_now"] += 1
        if row["oldest_at"] is None or entered < row["oldest_at"]:
            row["oldest_at"] = entered
            row["oldest_id"] = task_id

    def _stage_row(
        self, key: str, label: str, row: _StageTotals, external: dict[str, str]
    ) -> dict[str, object]:
        """One stage's report row: median stay, count now and the oldest."""
        oldest: dict[str, object] | None = None
        if row["oldest_id"] is not None and row["oldest_at"] is not None:
            oldest = {
                "external_id": external.get(row["oldest_id"], row["oldest_id"]),
                "seconds": int(max((self._now - row["oldest_at"]).total_seconds(), 0)),
                "entered_at": row["oldest_at"],
            }
        return {
            "key": key,
            "label": label,
            "median_seconds": round(median(row["dwells"])) if row["dwells"] else None,
            "count_now": row["count_now"],
            "oldest": oldest,
        }

    def _merged(self, events: list[Event], since: datetime | None) -> int:
        """The pull requests merged, from the ``pr.merged`` events in the period."""
        count = 0
        for event in events:
            if event.event_type != "pr.merged" or event.occurred_at is None:
                continue
            if since is not None and not (since <= event.occurred_at <= self._now):
                continue
            count += 1
        return count

    def summary(self, report: dict[str, object]) -> list[str]:
        """The two-line human summary of a report (the non-``--json`` output).

        Exactly two lines, so an operator gets the whole flow at a glance; an
        unknown measure is spelled out as such rather than shown as zero.
        """
        queue = report["queue"] if isinstance(report["queue"], dict) else {}
        parallel = report["parallelism"] if isinstance(report["parallelism"], dict) else {}
        lead = report["lead_time_seconds"] if isinstance(report["lead_time_seconds"], dict) else {}
        conflicts = report["conflicts"] if isinstance(report["conflicts"], dict) else {}
        ci = report["ci"] if isinstance(report["ci"], dict) else {}
        stuck = report["stuck"] if isinstance(report["stuck"], dict) else {}

        lead_text = _duration_or_unknown(lead.get("mean"))
        ci_text = _duration_or_unknown(ci.get("total_wait_seconds"))
        line_a = (
            f"{queue.get('Ready', 0)} ready, "
            f"{queue.get('In progress', 0)} in progress, "
            f"{queue.get('Waiting', 0)} waiting, "
            f"{queue.get('Completed', 0)} done; "
            f"lead {lead_text} over {lead.get('samples', 0)} delivered"
        )
        line_b = (
            f"max {parallel.get('max_concurrent', 0)} concurrent; "
            f"{conflicts.get('count', 0)} conflict(s); "
            f"CI {ci_text}; "
            f"{stuck.get('count', 0)} stuck"
        )
        return [line_a, line_b]

    def _queue(self, tasks: list[Task]) -> dict[str, int]:
        """Count every task by its current status (real zeros over all tasks)."""
        counts = dict.fromkeys(_QUEUE_STATUS_RANK, 0)
        for task in tasks:
            status = task.status if task.status in counts else "Paused or ended"
            counts[status] += 1
        return counts

    def _parallelism(self, attempts: list[Attempt]) -> dict[str, int]:
        """Live and historical concurrency, from the attempts' own intervals.

        ``currently_running`` is the number of attempts in an active status
        right now. ``max_concurrent`` is the largest number of attempts whose
        active intervals overlapped at once, swept over every interval
        ``[started_at, ended_at]`` (an attempt without an end is still open at
        ``now``). Interval data is always present on a stored attempt, so both
        are real measurements, not guesses.
        """
        currently = sum(1 for a in attempts if a.status in _ACTIVE_ATTEMPT_STATUSES)
        intervals: list[tuple[datetime, datetime]] = []
        for a in attempts:
            if a.started_at is None:
                continue
            end = a.ended_at or self._now
            intervals.append((a.started_at, end))
        max_concurrent = _max_overlap(intervals)
        return {"currently_running": currently, "max_concurrent": max_concurrent}

    def _lead_time(self, tasks: list[Task], attempts: list[Attempt]) -> dict[str, object]:
        """Mean/median time from an order to a verified delivery.

        One sample per completed attempt: the time from its task's creation
        until the attempt ended. With no completed attempt the mean and median
        are unknown (``None``) — never presented as zero.
        """
        created = {t.id: t.created_at for t in tasks}
        samples = [
            max((a.ended_at - created[a.task_id]).total_seconds(), 0)
            for a in attempts
            if a.status == "completed"
            and a.ended_at is not None
            and a.task_id in created
            and created[a.task_id] is not None
        ]
        if not samples:
            return {"mean": None, "median": None, "samples": 0, "unknown": True}
        ordered = sorted(samples)
        mid = len(ordered) // 2
        median = ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2
        return {
            "mean": round(sum(samples) / len(samples)),
            "median": round(median),
            "samples": len(samples),
            "unknown": False,
        }

    def _conflicts(self, events: list[Event]) -> dict[str, object]:
        """The conflicts the log records, by this module's one convention."""
        matches = [e for e in events if _is_conflict(e)]
        return {"count": len(matches)}

    def _delivery_work(self, events: list[Event]) -> dict[str, object]:
        """The measured work of delivered PRs, summed over ``loop.delivered``.

        The work a delivery actually did is recorded on its ``loop.delivered``
        event (t-GH-501): distinct commits and the PR's diff size, read from
        the gateway when the delivery landed. A poll that only advances a
        timestamp records no commit and no diff, so it contributes nothing
        here — this is the per-delivery measure, not ``task.progress`` rows.
        Each part is summed exactly; when no delivery carries a measured part
        that part is ``None`` (unknown, never 0), so an empty history or a
        measure the gateway did not return is never read as zero work.
        """
        deliveries = 0
        totals: dict[str, int | None] = dict.fromkeys(("commits", *_DIFF_PARTS))
        for event in events:
            if event.event_type != "loop.delivered":
                continue
            deliveries += 1
            _add_delivery_work(totals, event.payload)
        return {
            "deliveries": deliveries,
            "commits": totals["commits"],
            "diff": {key: totals[key] for key in _DIFF_PARTS},
        }

    def _ci_waits(self, conditions: list[CiWaitCondition], events: list[Event]) -> dict[str, object]:
        """CI waits and their total wait time.

        ``currently_waiting`` is the number of unresolved waits; ``resolved``
        is how many have resolved. ``total_wait_seconds`` sums, over the
        resolved waits that have a matching ``ci.result`` event, the time from
        the wait being created to that result. If no resolved wait shows a
        ``ci.result`` event the total is unknown (``None``), never zero.
        """
        result_by_task = _latest_ci_results(events)
        currently = 0
        resolved = 0
        durations: list[float] = []
        for c in conditions:
            if not c.resolved:
                currently += 1
                continue
            resolved += 1
            end = result_by_task.get(c.task_id)
            if end is not None:
                durations.append(max((end - c.created_at).total_seconds(), 0))
        return {
            "currently_waiting": currently,
            "resolved": resolved,
            "total_wait_seconds": round(sum(durations)) if durations else None,
        }

    def _stuck(self, conditions: list[CiWaitCondition]) -> dict[str, object]:
        """Stuck work: waits that ended red after the automatic retry."""
        stuck = [c for c in conditions if c.stuck]
        return {"count": len(stuck), "task_ids": [c.task_id for c in stuck]}


#: The parts of a delivered PR's diff the flow view sums (t-GH-501).
_DIFF_PARTS = ("files", "additions", "deletions")


def _add_count(totals: dict[str, int | None], key: str, value: object) -> None:
    """Add a measured count to its total; anything but a plain int is not a measure."""
    if isinstance(value, int) and not isinstance(value, bool):
        totals[key] = (totals[key] or 0) + value


def _add_delivery_work(totals: dict[str, int | None], payload: object) -> None:
    """Add one ``loop.delivered`` payload's commits and diff to the totals."""
    work = payload.get("work") if isinstance(payload, dict) else None
    if not isinstance(work, dict):
        return
    _add_count(totals, "commits", work.get("commits"))
    diff = work.get("diff")
    if not isinstance(diff, dict):
        return
    for key in _DIFF_PARTS:
        _add_count(totals, key, diff.get(key))


def _latest_ci_results(events: list[Event]) -> dict[str, datetime]:
    """The time of each task's latest ``ci.result`` event."""
    result_by_task: dict[str, datetime] = {}
    for e in events:
        if e.event_type != "ci.result" or e.task_id is None:
            continue
        timepoint = e.recorded_at or e.occurred_at
        if timepoint is None:
            continue
        prev = result_by_task.get(e.task_id)
        if prev is None or timepoint > prev:
            result_by_task[e.task_id] = timepoint
    return result_by_task


def _max_overlap(intervals: list[tuple[datetime, datetime]]) -> int:
    """The largest number of (start, end) intervals open at the same time."""
    if not intervals:
        return 0
    events_sweep: list[tuple[datetime, int]] = []
    for start, end in intervals:
        events_sweep.append((start, +1))
        events_sweep.append((end, -1))  # a closed end ends the interval
    events_sweep.sort(key=lambda pair: (pair[0], pair[1]))
    active = 0
    peak = 0
    for _time, delta in events_sweep:
        active += delta
        peak = max(peak, active)
    return peak


#: The stages of CLI-R50, in the order ``flow --stages`` shows them: the report
#: key, the label shown, and the event types whose arrival moves an issue into
#: the stage. ``ready`` has no recorded event out of scope for t-GH-750, so it
#: always reads ``unknown``; the rest are the stage-move events the flow view
#: reads back from the log alone (CLI-R50).
_STAGES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("ready", "ready", ()),
    ("picked", "picked", ("delivery.picked", "loop.picked")),
    ("pr_opened", "PR opened", ("pr.opened",)),
    ("checks", "checks", ("pr.checks",)),
    ("merged", "merged", ("pr.merged",)),
    ("need_you", "need you", ("operator.asked",)),
    ("merge_blocked", "merge blocked", ("pr.blocked",)),
    ("waiting", "waiting", ("task.waiting",)),
)

#: Event type to the stage key it enters (``_STAGES`` as one lookup table).
_STAGE_BY_EVENT: dict[str, str] = {event_type: key for key, _label, types in _STAGES for event_type in types}

#: The stages an issue leaves the flow through, so nobody waits in them: a
#: merged issue is done, so it never counts in a stage's "now" (t-GH-750).
_TERMINAL_STAGES: frozenset[str] = frozenset({"merged"})


class _StageTotals(TypedDict):
    """The per-stage accumulators for ``FlowView.stages``, typed for mypy."""

    dwells: list[float]
    count_now: int
    oldest_id: str | None
    oldest_at: datetime | None


def _stage_entries(events: Iterable[Event]) -> dict[str, list[tuple[datetime, str]]]:
    """Each task's stage-entry timeline: sorted ``(time, stage)`` pairs.

    A stage-move event (``delivery.picked``, ``pr.opened``, ``pr.checks``,
    ``pr.merged``, ``operator.asked``, ``pr.blocked``, ``task.waiting``) marks
    the issue moving into that stage. Consecutive entries of the same stage (a
    rerun check, a repick) collapse to the earliest, so a stage is not left
    and re-entered unless another stage intervened in between (CLI-R50).
    """
    per_task: dict[str, list[tuple[datetime, str]]] = {}
    for event in sorted(events, key=_when):
        if event.task_id is None or event.occurred_at is None:
            continue
        stage = _STAGE_BY_EVENT.get(event.event_type)
        if stage is None:
            continue
        entries = per_task.setdefault(event.task_id, [])
        if entries and entries[-1][1] == stage:
            continue  # still the same stage: one stay, earliest entry kept
        entries.append((event.occurred_at, stage))
    return per_task


def _duration_or_unknown(value: object) -> str:
    """``12s``, or ``unknown`` when the measure has no data (never zero)."""
    if not isinstance(value, (int, float)):
        return "unknown"
    return f"{int(value)}s"


__all__ = ["CheckTime", "FlowRecords", "FlowView", "check_time", "flow_report"]
