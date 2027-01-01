"""The log folded into an iteration report's delivery numbers (GEN-R6).

One pass over the log's records gives how many attempts ran, merged and
stopped, what they cost, how long they took and why most stopped. The
numbers land in the report model of :mod:`dev_org.core.observe.report.report.model`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

from dev_org.core.generation.judge.step_ins import event_step_in
from dev_org.core.observe.report.report.engine_errors import EngineErrors, engine_errors
from dev_org.core.observe.report.report.model import Count, Deliveries, IdleSpells, Relief, StoppedMost, _int
from dev_org.core.observe.report.report.step_in_rows import EDITED, StepInRow

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from dev_org.core.observe.log.log import LogRecord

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
    "model_unknown": "the model provider does not know the model",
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


@dataclass
class _Spell:
    """One idle spell, as ``flow.idle``, ``flow.relieved`` and ``flow.idle_ended`` tell it."""

    blocker: str
    named_at: datetime | None
    idle_s: float
    rule: str | None = None
    relieved_s: float | None = None
    ended_s: float | None = None

    def seconds(self) -> float:
        """How long the lanes stood idle: to the spell's end, its relief, or its naming."""
        for known in (self.ended_s, self.relieved_s):
            if known is not None:
                return known
        return self.idle_s


@dataclass(frozen=True)
class DeliveryTotals:
    """The deliveries block, the main stop cause, the idle spells, the engine errors and the step-ins."""

    deliveries: Deliveries
    stopped_most: StoppedMost
    idle: IdleSpells = field(default_factory=IdleSpells)
    engine_errors: EngineErrors = field(default_factory=lambda: EngineErrors(models=()))
    step_ins: tuple[StepInRow, ...] = ()


@dataclass
class _Fold:
    """What the pass over the log has counted so far."""

    attempts: dict[tuple[int | None, int | None], _Attempt] = field(default_factory=dict)
    opened: dict[int, datetime] = field(default_factory=dict)
    merged: dict[int, datetime] = field(default_factory=dict)
    failed_prs: set[int] = field(default_factory=set)
    closed_without_merge: int = 0
    step_ins: list[StepInRow] = field(default_factory=list)
    money: list[Decimal] = field(default_factory=list)
    money_missing: bool = False
    last_time: datetime | None = None
    spells: list[_Spell] = field(default_factory=list)
    idle_lessons: int = 0


@dataclass(frozen=True)
class _Seen:
    """One record as a counting step gets it: its time and its attempt, if known."""

    record: LogRecord
    when: datetime | None
    attempt: _Attempt | None


def delivery_totals(records: Iterable[LogRecord]) -> DeliveryTotals:
    """Fold one iteration's log records into the deliveries block.

    Counts only what the log proves: an attempt starts at ``started`` and
    ends at its merge or its end event; a pull request is opened and merged
    once; a delivery landed with no repair when nothing after its pull
    request opened changed it (a commit, a step-in, a failed check or
    used-up time, GEN-R25). What the log does not hold is ``unknown``.
    Each event is counted by its own step in ``_COUNTERS``.
    """
    fold = _Fold()
    ordered = sorted(records, key=_order)
    for record in ordered:
        when = _time(record.occurred_at)
        count = _COUNTERS.get(record.event_type)
        if count is not None:
            attempt = fold.attempts.get((record.issue, record.attempt))
            count(fold, _Seen(record=record, when=when, attempt=attempt))
        if when is not None:
            fold.last_time = when if fold.last_time is None else max(fold.last_time, when)
    return replace(_totals(fold), engine_errors=engine_errors(ordered))


# -- one counting step per log event --------------------------------------


def _count_started(fold: _Fold, seen: _Seen) -> None:
    """``delivery.started``: an attempt begins, once."""
    record = seen.record
    key = (record.issue, record.attempt)
    attempt = fold.attempts.setdefault(key, _Attempt(issue=record.issue, number=record.attempt))
    attempt.started_at = attempt.started_at or seen.when


def _count_committed(fold: _Fold, seen: _Seen) -> None:
    """``work.committed``: a commit after a pull request opened is a repair."""
    when = seen.when
    if when is None:
        return
    for other in _in_flight(fold.attempts, seen.record.issue, when):
        if other.opened_pr_at is not None and when > other.opened_pr_at:
            other.repaired = True


def _count_operator_spoke(fold: _Fold, seen: _Seen) -> None:
    """``operator.answered`` or ``operator.said``: a step-in that repairs, unless it approves (GEN-R25)."""
    kind = event_step_in(seen.record.event_type, seen.record.payload)
    if kind is None:
        return
    in_flight = _in_flight(fold.attempts, seen.record.issue, seen.when)
    if not in_flight:
        return
    _add_step_in(fold, seen, kind)
    for other in in_flight:
        other.repaired = True


def _count_issue_edited(fold: _Fold, seen: _Seen) -> None:
    """``issue.edited``: the operator editing a running issue is a step-in."""
    if seen.record.payload.get("by") != "operator":
        return
    if _in_flight(fold.attempts, seen.record.issue, seen.when):
        _add_step_in(fold, seen, EDITED)


def _add_step_in(fold: _Fold, seen: _Seen, kind: str) -> None:
    """Keep one step-in as its row; the count is the number of rows."""
    fold.step_ins.append(StepInRow(at=seen.when, issue=seen.record.issue, kind=kind))


def _count_pr_opened(fold: _Fold, seen: _Seen) -> None:
    """``pr.opened``: a pull request opens, and its attempt learns when."""
    pr = _int(seen.record.payload.get("pr"))
    if pr is None or seen.when is None:
        return
    fold.opened[pr] = seen.when
    if seen.attempt is not None:
        seen.attempt.pr = pr
        seen.attempt.opened_pr_at = seen.when


def _count_pr_checks(fold: _Fold, seen: _Seen) -> None:
    """``pr.checks``: a failed run marks the pull request and its attempt."""
    if seen.record.payload.get("outcome") != "failed":
        return
    pr = _int(seen.record.payload.get("pr"))
    if pr is not None:
        fold.failed_prs.add(pr)
    if seen.attempt is not None:
        seen.attempt.failed_check = True


def _count_local_checks(_fold: _Fold, seen: _Seen) -> None:
    """``checks.local``: a failed local run marks its attempt."""
    if seen.record.payload.get("outcome") == "failed" and seen.attempt is not None:
        seen.attempt.failed_check = True


def _count_session_ended(fold: _Fold, seen: _Seen) -> None:
    """``session.ended``: a turn's used-up time and the money it reported."""
    if seen.record.payload.get("stop_reason") == "out_of_time" and seen.attempt is not None:
        seen.attempt.out_of_time = True
    reported, amount = _money_of(seen.record)
    if reported and amount is not None:
        fold.money.append(amount)
    else:
        fold.money_missing = True


def _count_finished(fold: _Fold, seen: _Seen) -> None:
    """``delivery.finished``: an attempt ends, with the reason it gives; the operator's stop is a step-in."""
    reason = seen.record.payload.get("reason")
    kind = event_step_in(seen.record.event_type, seen.record.payload)
    if kind is not None:
        _add_step_in(fold, seen, kind)
    attempt = seen.attempt
    if attempt is None:
        return
    attempt.ended = reason if isinstance(reason, str) else None
    attempt.ended_at = seen.when or attempt.ended_at
    if reason == "out_of_time":
        attempt.out_of_time = True
    if reason in {"pr_checks_failed", "local_checks_failed"}:
        attempt.failed_check = True
    if reason == "pr_closed":
        fold.closed_without_merge += 1


def _count_pr_merged(fold: _Fold, seen: _Seen) -> None:
    """``pr.merged``: a pull request merges, and its attempt lands."""
    pr = _int(seen.record.payload.get("pr"))
    if pr is not None and seen.when is not None:
        fold.merged[pr] = seen.when
    _land(seen)


def _count_issue_closed(_fold: _Fold, seen: _Seen) -> None:
    """``issue.closed``: the issue's running attempt lands."""
    _land(seen)


#: The rule the idle lesson names in ``flow.lesson_filed`` and ``flow.lesson_commented``.
_IDLE_LESSON_RULE = "idle-unexplained"


def _count_idle(fold: _Fold, seen: _Seen) -> None:
    """``flow.idle``: the idle watch names a spell, once past its limit."""
    payload = seen.record.payload
    idle_s = _seconds(payload.get("idle_s")) or 0.0
    fold.spells.append(_Spell(blocker=str(payload.get("blocker") or ""), named_at=seen.when, idle_s=idle_s))


def _count_relieved(fold: _Fold, seen: _Seen) -> None:
    """``flow.relieved``: a rule lifts the spell's blocker, so the spell lasted until now."""
    payload = seen.record.payload
    named = payload.get("spell")
    blocker = str(named.get("blocker") or "") if isinstance(named, Mapping) else ""
    spell = _open_spell(fold, blocker or str(payload.get("blocker") or ""))
    if spell is None or spell.rule is not None:
        return
    spell.rule = str(payload.get("rule") or "a rule")
    since = 0.0
    if seen.when is not None and spell.named_at is not None:
        since = max((seen.when - spell.named_at).total_seconds(), 0.0)
    spell.relieved_s = spell.idle_s + since


def _count_idle_ended(fold: _Fold, seen: _Seen) -> None:
    """``flow.idle_ended``: the spell ends, with the whole time it lasted."""
    payload = seen.record.payload
    spell = _open_spell(fold, str(payload.get("blocker") or ""))
    if spell is not None:
        spell.ended_s = _seconds(payload.get("idle_s")) or spell.seconds()


def _count_idle_lesson(fold: _Fold, seen: _Seen) -> None:
    """``flow.lesson_filed`` or ``flow.lesson_commented``: a spell no rule explains got its lesson."""
    if seen.record.payload.get("rule") == _IDLE_LESSON_RULE:
        fold.idle_lessons += 1


def _open_spell(fold: _Fold, blocker: str) -> _Spell | None:
    """The latest spell on ``blocker`` that has not ended, or the latest open one."""
    open_spells = [spell for spell in fold.spells if spell.ended_s is None]
    for spell in reversed(open_spells):
        if spell.blocker == blocker:
            return spell
    return open_spells[-1] if open_spells and not blocker else None


def _seconds(value: object) -> float | None:
    """A number of seconds from a payload, or ``None``; a bool is not one."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _land(seen: _Seen) -> None:
    """Mark the record's attempt, if any, as merged at the record's time."""
    if seen.attempt is not None:
        seen.attempt.merged = True
        seen.attempt.ended_at = seen.when or seen.attempt.ended_at


#: Each log event the totals count, with the step that counts it.
_COUNTERS: Mapping[str, Callable[[_Fold, _Seen], None]] = {
    "delivery.started": _count_started,
    "work.committed": _count_committed,
    "operator.answered": _count_operator_spoke,
    "operator.said": _count_operator_spoke,
    "issue.edited": _count_issue_edited,
    "pr.opened": _count_pr_opened,
    "pr.checks": _count_pr_checks,
    "checks.local": _count_local_checks,
    "session.ended": _count_session_ended,
    "delivery.finished": _count_finished,
    "pr.merged": _count_pr_merged,
    "issue.closed": _count_issue_closed,
    "flow.idle": _count_idle,
    "flow.relieved": _count_relieved,
    "flow.idle_ended": _count_idle_ended,
    "flow.lesson_filed": _count_idle_lesson,
    "flow.lesson_commented": _count_idle_lesson,
}


# -- the counts turned into the deliveries block --------------------------


def _totals(fold: _Fold) -> DeliveryTotals:
    """The deliveries block and the main stop cause, from a finished pass."""
    started = _settled(fold)
    opened_count = len(fold.opened)
    merged_count = len(fold.merged)
    return DeliveryTotals(
        deliveries=Deliveries(
            pull_requests_opened=Count(value=opened_count),
            merged=Count(value=merged_count),
            closed_without_merge=Count(value=fold.closed_without_merge),
            still_open=Count(value=max(opened_count - merged_count - fold.closed_without_merge, 0)),
            opening_to_merge_median_s=Count(value=_median(_durations(fold))),
            landed_with_no_repair=Count(value=_count(started, _landed_clean)),
            ran_out_of_time=Count(value=_count(started, lambda attempt: attempt.out_of_time)),
            checks_failed_on_pr=Count(value=len(fold.failed_prs)),
            attempts=Count(value=len(started)),
            most_at_once=Count(value=_most_at_once(started, fallback=fold.last_time)),
            operator_step_ins=Count(value=len(fold.step_ins)),
            reviews_asking_changes=Count(),
            cost=_cost(fold),
        ),
        stopped_most=_stopped_most(started),
        idle=_idle(fold),
        step_ins=tuple(fold.step_ins),
    )


def _idle(fold: _Fold) -> IdleSpells:
    """The idle spells' counts, or unknown counts when the window held none."""
    if not fold.spells:
        return IdleSpells()
    reliefs = tuple(
        Relief(blocker=spell.blocker, rule=spell.rule, minutes=_minutes(spell.seconds()))
        for spell in fold.spells
        if spell.rule is not None
    )
    return IdleSpells(
        spells=Count(value=len(fold.spells)),
        idle_minutes=Count(value=_minutes(sum(spell.seconds() for spell in fold.spells))),
        relieved=Count(value=len(reliefs)),
        lessons=Count(value=fold.idle_lessons),
        reliefs=reliefs,
    )


def _minutes(seconds: float) -> int:
    """Whole minutes, rounded, from seconds."""
    return round(seconds / 60)


def _settled(fold: _Fold) -> list[_Attempt]:
    """The attempts that started, with failed checks and repairs carried over."""
    started = [attempt for attempt in fold.attempts.values() if attempt.started_at is not None]
    for attempt in started:
        if attempt.pr is not None and attempt.pr in fold.failed_prs:
            attempt.failed_check = True
        if attempt.merged and (attempt.failed_check or attempt.out_of_time):
            attempt.repaired = True
    return started


def _durations(fold: _Fold) -> list[int]:
    """Whole seconds from opening to merge, per pull request, sorted."""
    return sorted(
        int((fold.merged[pr] - fold.opened[pr]).total_seconds())
        for pr in fold.merged
        if pr in fold.opened and fold.merged[pr] >= fold.opened[pr]
    )


def _landed_clean(attempt: _Attempt) -> bool:
    """Whether an attempt merged with nothing repairing it on the way."""
    return attempt.merged and not attempt.repaired


def _count(attempts: list[_Attempt], test: Callable[[_Attempt], bool]) -> int:
    """How many of ``attempts`` pass ``test``."""
    return sum(1 for attempt in attempts if test(attempt))


def _cost(fold: _Fold) -> str | None:
    """The summed money, or ``None`` when any turn left it unreported."""
    if not fold.money or fold.money_missing:
        return None
    return _sum_money(fold.money)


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
