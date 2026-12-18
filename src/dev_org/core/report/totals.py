"""The log folded into an iteration report's delivery numbers (GEN-R6).

One pass over the log's records gives how many attempts ran, merged and
stopped, what they cost, how long they took and why most stopped. The
numbers land in the report model of :mod:`dev_org.core.report.model`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

from dev_org.core.report.model import Count, Deliveries, StoppedMost, _int

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.core.log import LogRecord

# -- the log folded into delivery numbers ---------------------------------

#: Words for each end code the log writes, as the report names a cause.
_CAUSE_WORDS = {
    "out_of_time": "ran out of time",
    "pr_checks_failed": "checks failed on a pull request",
    "local_checks_failed": "local checks failed",
    "no_change": "the engine changed nothing",
    "engine_died": "the engine process ended",
    "conflict": "the branch conflicts with the main branch",
    "question": "it asked the operator",
    "pr_closed": "a pull request was closed without a merge",
    "no_credit": "no credit at the model provider",
    "no_access": "the model provider refuses the key",
    "provider_limit": "the model provider's limit is reached",
    "stopped_by_operator": "the operator stopped it",
    "ready_removed": "ready was taken off the issue",
    "issue_closed": "the issue was closed",
    "loop_ended": "the loop went down",
}


@dataclass
class _Attempt:
    """One attempt, as the log tells it, for folding into the totals."""

    issue: int | None
    number: int | None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    opened_pr_at: datetime | None = None
    pr: int | None = None
    merged: bool = False
    failed_check: bool = False
    out_of_time: bool = False
    repaired: bool = False
    ended: str | None = None


@dataclass(frozen=True)
class DeliveryTotals:
    """The deliveries block and the cause that stopped most attempts."""

    deliveries: Deliveries
    stopped_most: StoppedMost


def delivery_totals(records: Iterable[LogRecord]) -> DeliveryTotals:  # noqa: C901, PLR0912, PLR0915 - one pass, one branch per log event
    """Fold one iteration's log records into the deliveries block.

    Counts only what the log proves: an attempt starts at ``started`` and
    ends at its merge or its end event; a pull request is opened and merged
    once; a delivery landed with no repair when nothing after its pull
    request opened changed it (a commit, a step-in, a failed check or
    used-up time, GEN-R25). What the log does not hold is ``unknown``.
    """
    ordered = sorted(records, key=_order)
    attempts: dict[tuple[int | None, int | None], _Attempt] = {}
    opened: dict[int, datetime] = {}
    merged: dict[int, datetime] = {}
    failed_prs: set[int] = set()
    closed_without_merge = 0
    step_ins = 0
    money: list[Decimal] = []
    money_missing = False
    last_time: datetime | None = None

    for record in ordered:
        when = _time(record.occurred_at)
        key = (record.issue, record.attempt)
        attempt = attempts.get(key)
        if record.event_type == "delivery.started":
            attempt = attempts.setdefault(key, _Attempt(issue=record.issue, number=record.attempt))
            attempt.started_at = attempt.started_at or when
        elif record.event_type == "work.committed":
            for other in _in_flight(attempts, record.issue, when):
                if other.opened_pr_at is not None and when is not None and when > other.opened_pr_at:
                    other.repaired = True
        elif record.event_type in {"operator.answered", "operator.said"}:
            in_flight = _in_flight(attempts, record.issue, when)
            if in_flight:
                step_ins += 1
                for other in in_flight:
                    other.repaired = True
        elif record.event_type == "issue.edited":
            if record.payload.get("by") == "operator" and _in_flight(attempts, record.issue, when):
                step_ins += 1
        elif record.event_type == "pr.opened":
            pr = _int(record.payload.get("pr"))
            if pr is not None:
                if when is not None:
                    opened[pr] = when
                if attempt is not None and when is not None:
                    attempt.pr = pr
                    attempt.opened_pr_at = when
        elif record.event_type == "pr.checks":
            if record.payload.get("outcome") == "failed":
                pr = _int(record.payload.get("pr"))
                if pr is not None:
                    failed_prs.add(pr)
                if attempt is not None:
                    attempt.failed_check = True
        elif record.event_type == "checks.local":
            if record.payload.get("outcome") == "failed" and attempt is not None:
                attempt.failed_check = True
        elif record.event_type == "session.ended":
            if record.payload.get("stop_reason") == "out_of_time" and attempt is not None:
                attempt.out_of_time = True
            reported, amount = _money_of(record)
            if reported and amount is not None:
                money.append(amount)
            else:
                money_missing = True
        elif record.event_type == "delivery.finished":
            if attempt is not None:
                reason = record.payload.get("reason")
                attempt.ended = reason if isinstance(reason, str) else None
                attempt.ended_at = when or attempt.ended_at
                if reason == "out_of_time":
                    attempt.out_of_time = True
                if reason in {"pr_checks_failed", "local_checks_failed"}:
                    attempt.failed_check = True
                if reason == "pr_closed":
                    closed_without_merge += 1
        elif record.event_type == "pr.merged":
            pr = _int(record.payload.get("pr"))
            if pr is not None and when is not None:
                merged[pr] = when
            if attempt is not None:
                attempt.merged = True
                attempt.ended_at = when or attempt.ended_at
        elif record.event_type == "issue.closed" and attempt is not None:
            attempt.merged = True
            attempt.ended_at = when or attempt.ended_at
        if when is not None:
            last_time = when if last_time is None else max(last_time, when)

    started = [attempt for attempt in attempts.values() if attempt.started_at is not None]
    for attempt in started:
        if attempt.pr is not None and attempt.pr in failed_prs:
            attempt.failed_check = True
        if attempt.merged and (attempt.repaired or attempt.failed_check or attempt.out_of_time):
            attempt.repaired = True
    merged_count = len(merged)
    opened_count = len(opened)
    durations = sorted(
        int((merged[pr] - opened[pr]).total_seconds())
        for pr in merged
        if pr in opened and merged[pr] >= opened[pr]
    )
    return DeliveryTotals(
        deliveries=Deliveries(
            pull_requests_opened=Count(value=opened_count),
            merged=Count(value=merged_count),
            closed_without_merge=Count(value=closed_without_merge),
            still_open=Count(value=max(opened_count - merged_count - closed_without_merge, 0)),
            opening_to_merge_median_s=Count(value=_median(durations)),
            landed_with_no_repair=Count(
                value=sum(1 for attempt in started if attempt.merged and not attempt.repaired)
            ),
            ran_out_of_time=Count(value=sum(1 for attempt in started if attempt.out_of_time)),
            checks_failed_on_pr=Count(value=len(failed_prs)),
            attempts=Count(value=len(started)),
            most_at_once=Count(value=_most_at_once(started, fallback=last_time)),
            operator_step_ins=Count(value=step_ins),
            reviews_asking_changes=Count(),
            cost=_sum_money(money) if money and not money_missing else None,
        ),
        stopped_most=_stopped_most(started),
    )


def _order(record: LogRecord) -> tuple[str, int]:
    """The log's order: by time, then by the store's number (LOG-R4)."""
    return (record.occurred_at, record.seq or 0)


def _time(value: str) -> datetime | None:
    """A record's UTC time, or ``None`` when it cannot be read."""
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _in_flight(
    attempts: Mapping[tuple[int | None, int | None], _Attempt],
    issue: int | None,
    when: datetime | None,
) -> list[_Attempt]:
    """The attempts of one issue that had started and not ended at ``when``."""
    found: list[_Attempt] = []
    for attempt in attempts.values():
        if issue is not None and attempt.issue != issue:
            continue
        if attempt.started_at is None:
            continue
        if when is not None and attempt.started_at > when:
            continue
        if attempt.ended_at is not None and when is not None and attempt.ended_at <= when:
            continue
        found.append(attempt)
    return found


def _money_of(record: LogRecord) -> tuple[bool, Decimal | None]:
    """Whether a turn reported money, and the amount when it did (LOG-R23)."""
    used = record.payload.get("used")
    if not isinstance(used, Mapping):
        return (False, None)
    money = used.get("money")
    if money is None:
        return (False, None)
    if not isinstance(money, Mapping):
        return (True, None)
    try:
        return (True, Decimal(str(money.get("amount"))))
    except InvalidOperation, ValueError:
        return (True, None)


def _sum_money(parts: list[Decimal]) -> str:
    """The sum of reported money, as the engine's decimal form."""
    return f"{sum(parts, Decimal(0)).normalize():f}"


def _median(numbers: list[int]) -> int | None:
    """The median of whole seconds, or ``None`` when nothing was measured."""
    if not numbers:
        return None
    middle = len(numbers) // 2
    if len(numbers) % 2:
        return numbers[middle]
    return round((numbers[middle - 1] + numbers[middle]) / 2)


def _most_at_once(attempts: list[_Attempt], *, fallback: datetime | None) -> int | None:
    """The most attempts that ran together, by their start and end times."""
    if not attempts:
        return None
    moments: list[tuple[datetime, int]] = []
    for attempt in attempts:
        if attempt.started_at is None:
            continue
        moments.append((attempt.started_at, 1))
        end = attempt.ended_at or fallback
        if end is not None:
            moments.append((end, -1))
    # An end before a start at the same moment, so one attempt handing over
    # to the next is never counted as two at once.
    moments.sort(key=lambda moment: (moment[0], moment[1]))
    running = most = 0
    for _, change in moments:
        running += change
        most = max(most, running)
    return most


def _stopped_most(attempts: list[_Attempt]) -> StoppedMost:
    """The cause that stopped most attempts that did not merge, in order."""
    causes: dict[str, int] = {}
    unmerged = 0
    for attempt in attempts:
        if attempt.merged:
            continue
        unmerged += 1
        if attempt.ended is not None:
            cause = _CAUSE_WORDS.get(attempt.ended, attempt.ended)
        elif attempt.failed_check:
            cause = _CAUSE_WORDS["pr_checks_failed"]
        elif attempt.out_of_time:
            cause = _CAUSE_WORDS["out_of_time"]
        elif attempt.ended_at is None:
            cause = "still running"
        else:
            cause = "no reason recorded"
        causes[cause] = causes.get(cause, 0) + 1
    if not causes:
        return StoppedMost()
    cause = max(causes, key=lambda name: causes[name])
    return StoppedMost(cause=cause, value=causes[cause], of=unmerged)
