"""When dev-org is stuck, it calls in a stronger engine (DEL-R59).

The loop cannot always find a cause on its own: a pull request that can
never merge stops every merge behind it, one issue fails again and again, a
restart does not bring the loop or the watch back, an alarm stands in the
health view. Each of these is visible in dev-org's own log long before a
person looks. DEL-R59 makes dev-org notice one of these from its own log
and start one Claude Code session in its own working copy to find and fix
the cause, and an outside session is the last resort.

This module owns the *policy* of that escalation and nothing concrete
(ADR-DEV-012): it knows the four stuck cases DEL-R59 names, knows how the
facts of each are read from the data the caller hands it, decides whether a
session may start now (never a second while one runs, a daily cap, a time
budget, and a usage limit that is reported, not retried), and shapes the
mandate the engine receives and the one notice the operator receives. The
caller (the composition root, ``service.py``) supplies the raw log records
and health facts as data and supplies the concrete engine callable; the
core never reads a file or starts an engine itself.

The engine is a plain callable ``start(mandate: str)`` the caller wires to
its Claude Code adapter. The session state (one active session, today's
count) is kept through a small ``EscalationStateStore`` protocol the caller
implements over durable JSON, exactly as ``merge.py`` keeps its state.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

#: The four stuck cases DEL-R59 names, in the order their evidence reads.
#: Each is a stable kind the mandate and the notice can name.
NO_MERGE = "no_merge"
REPEATED_FAILURE = "repeated_failure"
LOOP_DOWN = "loop_down"
STANDING_ALARM = "standing_alarm"

#: How old a ``delivery.finished``/``loop.failed`` event must be to count as
#: one of the same issue's repeated failures (the recent window).
REPEAT_WINDOW_S = 6 * 60 * 60


@dataclass(frozen=True)
class StuckCase:
    """One DEL-R59 stuck case that now holds, with one line of evidence.

    ``kind`` is one of the four stuck kinds. ``evidence`` is a short human
    line drawn from dev-org's own log (for example ``#1304 failed 4 times in
    6 hours``); the mandate carries it verbatim so the engine reads the
    evidence, not a guess.
    """

    kind: str
    evidence: str


@dataclass(frozen=True)
class EscalationProbe:
    """The caller's answer to "is dev-org stuck now?".

    The caller (``service.py``) gathers each fact from dev-org's own log and
    the health view and passes it in; the core decides which case holds. When
    more than one case holds, the caller picks the priority order; the probe
    carries the highest-priority one already chosen plus every line of log
    evidence, so the mandate is charged with the whole picture, not a single
    line.

    ``case`` is None when no DEL-R59 case holds, so the loop does nothing.
    """

    case: StuckCase | None = None
    log_lines: tuple[str, ...] = ()


@dataclass(frozen=True)
class EscalationPolicy:
    """The standing bounds of an escalation (DEL-R59), from the caller.

    ``session_time_s`` is the time budget one session may run before it is
    ended. ``sessions_per_day`` is the daily cap on sessions, keeping the
    spend inside the owner's Claude subscription; the cap resets each calendar
    day.
    """

    session_time_s: int = 45 * 60
    sessions_per_day: int = 2


@dataclass
class EscalationState:
    """What an escalation remembers between looks (one copy at a time).

    ``active`` records that one Claude Code session is running; ``started_at``
    is the moment it began (``None`` when nothing is active), so the caller
    can end a session whose time budget has passed. ``started_count`` and
    ``day`` hold today's count so a daily cap is not forgotten by a restart.
    """

    active: bool = False
    started_at: str | None = None
    started_count: int = 0
    day: str = ""

    def to_dict(self) -> dict[str, object]:
        """The JSON shape persisted on disk."""
        return {
            "active": self.active,
            "started_at": self.started_at,
            "started_count": self.started_count,
            "day": self.day,
        }

    @classmethod
    def from_dict(cls, data: object) -> EscalationState:
        """Read the persisted shape; a missing or malformed file is the default."""
        if not isinstance(data, dict):
            return cls()
        return cls(
            active=bool(data.get("active", False)),
            started_at=str(data["started_at"]) if data.get("started_at") else None,
            started_count=int(data.get("started_count") or 0),
            day=str(data.get("day") or ""),
        )


class EscalationStateStore(Protocol):
    """Durable on/off state the caller implements over JSON (like ``MergeStateStore``)."""

    def load(self) -> EscalationState:
        """Read the durable escalation state; missing means the default."""
        ...

    def save(self, state: EscalationState) -> None:
        """Write the escalation state durably and atomically."""
        ...


#: Every outcome a look can reach, so a test can assert exactly the path.
NOT_STUCK = "not_stuck"
ALREADY_RUNNING = "already_running"
DAILY_CAP_REACHED = "daily_cap_reached"
USAGE_LIMIT_REACHED = "usage_limit_reached"
STARTED = "started"


@dataclass(frozen=True)
class EscalationDecision:
    """What one look decided, and the words it carries.

    ``outcome`` is one of the five closed outcomes. ``mandate`` is the text
    handed to the engine when a session starts. ``notice`` is the one notice
    the operator reads, naming the action, following DEL-R59's "one notice
    naming the action, and the session ends instead of waiting". ``case`` is
    the stuck kind the look acted on, for the log.
    """

    outcome: str = NOT_STUCK
    mandate: str = ""
    notice: str = ""
    case: str = ""

    @property
    def started(self) -> bool:
        """Whether the look started a session."""
        return self.outcome == STARTED


class Escalator:
    """Decide and act on one stuck look, one session at a time.

    The ``start`` callable opens the actual Claude Code session with the
    mandate this module builds; the core never knows how it works. The caller
    passes the concrete callable (ADR-DEV-012). ``store`` keeps the active
    session and today's count durably; ``now`` is the one clock, injectable
    so a test pins the day and the time budget without waiting.
    """

    def __init__(
        self,
        *,
        start: Callable[[str], object],
        store: EscalationStateStore,
        policy: EscalationPolicy | None = None,
        usage_ok: Callable[[], bool] | None = None,
        now: Callable[[], datetime] | datetime | None = None,
    ) -> None:
        """Bind the escalator to its engine, store, policy and clock.

        ``start`` is the engine callable that opens one session with the
        mandate; ``usage_ok`` answers whether the owner's subscription has
        budget for another session (``None`` means it always has), so a
        subscription limit is reported, never retried, exactly as the
        claude-code adapter refuses a spent window (t-GH-284).
        """
        self.start = start
        self.store = store
        self.policy = policy or EscalationPolicy()
        self._usage_ok = usage_ok
        self._now = _now_fn(now)

    # -- the decision ------------------------------------------------------

    def decide(self, probe: EscalationProbe) -> EscalationDecision:
        """One stuck look: decide whether and how to escalate, acting on the choice.

        No stuck case means nothing happens. When a session is already active,
        the look refuses a second (DEL-R59's "never a second while one runs"),
        even if the probe is still stuck; the running session finishes instead.
        A spent daily cap or a spent subscription budget is reported, never
        retried. Otherwise a session is started with a mandate built from the
        evidence and the DEL-R59 instruction, and the state is marked active
        and counted.
        """
        if probe.case is None:
            return EscalationDecision(outcome=NOT_STUCK)
        state = _start_of_day(self.store.load(), self._now())
        if state.active:
            return EscalationDecision(
                outcome=ALREADY_RUNNING,
                notice="one stuck-repair session is already running; it finishes before another starts",
                case=probe.case.kind,
            )
        if state.started_count >= self.policy.sessions_per_day:
            return EscalationDecision(
                outcome=DAILY_CAP_REACHED,
                notice=(
                    f"stuck-repair calls are capped at {self.policy.sessions_per_day} a day; "
                    "the cap is reached, so no session starts (the cause stays for a person)"
                ),
                case=probe.case.kind,
            )
        if self._usage_ok is not None and not self._usage_ok():
            return EscalationDecision(
                outcome=USAGE_LIMIT_REACHED,
                notice=(
                    "the Claude subscription budget for stuck-repair is spent; "
                    "no session starts, and nothing is retried (the cause stays for a person)"
                ),
                case=probe.case.kind,
            )
        mandate = _build_mandate(probe.case, probe.log_lines, self.policy)
        self.start(mandate)
        state.active = True
        state.started_at = self._now().isoformat()
        state.started_count += 1
        self.store.save(state)
        return EscalationDecision(
            outcome=STARTED,
            case=probe.case.kind,
            mandate=mandate,
            notice=(
                "one stuck-repair session started on the Claude subscription to find the cause; "
                "it works in dev-org's own working copy on "
                + _duration(self.policy.session_time_s)
                + " and ends instead of waiting"
            ),
        )

    def end_session(self) -> None:
        """Clear the active session (a timeout, a finish, or a failure).

        The caller calls this when the running session ends or its time budget
        passes, so the next stuck look may start a fresh one. The daily count
        is kept: ending a session does not refund today's quota.
        """
        state = self.store.load()
        state.active = False
        state.started_at = None
        self.store.save(state)

    def budget_spent(self, now: datetime | None = None) -> bool:
        """Whether the active session's time budget has passed.

        The caller polls this in its pause loop to end a session that has run
        past ``session_time_s`` instead of letting it run on.
        """
        if now is None:
            now = self._now()
        state = self.store.load()
        if not state.active or not state.started_at:
            return False
        try:
            started = datetime.fromisoformat(state.started_at)
        except ValueError:
            return False
        return now - started.astimezone() >= timedelta(seconds=self.policy.session_time_s)


# -- detection: read each DEL-R59 case from the caller's data ---------------


def repeated_failure_case(
    records: Sequence[Mapping[str, object]],
    *,
    now: datetime,
    attempts: int = 3,
    window_s: int = REPEAT_WINDOW_S,
) -> StuckCase | None:
    """The DEL-R59 case where one issue fails again and again, or None.

    ``records`` are the trace's log records (each a mapping with
    ``event_type``, ``task_id`` and ``occurred_at``). An issue that ended with
    a failure at least ``attempts`` times inside the recent ``window_s`` is a
    repeated failure whose cause the ordinary loop cannot find. The evidence
    names the issue and the count.
    """
    failed: dict[str, list[datetime]] = {}
    for record in records:
        event = record.get("event_type")
        if event not in ("delivery.finished", "loop.failed"):
            continue
        task = _issue_number(str(record.get("task_id") or ""))
        if not task:
            continue
        at = _event_time(record.get("occurred_at"))
        if at is None:
            continue
        if now - at <= timedelta(seconds=window_s):
            failed.setdefault(task, []).append(at)
    for task, times in failed.items():
        if len(times) >= attempts:
            return StuckCase(
                REPEATED_FAILURE,
                f"issue #{task} failed {len(times)} times in {_window_text(window_s)}",
            )
    return None


def no_merge_case(
    records: Sequence[Mapping[str, object]],
    *,
    now: datetime,
    bound_s: int,
    has_mergeable_work: bool,
) -> StuckCase | None:
    """The DEL-R59 case where nothing merged for a set time with work open.

    ``has_mergeable_work`` is the caller's read of whether an open, mergeable
    pull request is waiting (the caller reads the board/merge gates). When it
    is and the newest ``pr.merged`` event is older than ``bound_s``, dev-org
    has been unable to merge for the set time, so it calls in a stronger
    engine. No ``pr.merged`` event at all counts as never having merged.
    """
    if not has_mergeable_work:
        return None
    last_merge = _newest_merge(records, now, bound_s)
    if last_merge is not None:
        return None
    return StuckCase(
        NO_MERGE,
        "nothing merged for over " + _duration(bound_s) + " while a mergeable pull request waits",
    )


def loop_down_case(*, loop_is_running: bool, restart_was_tried: bool) -> StuckCase | None:
    """The DEL-R59 case where the loop or watch is down after a restart was tried.

    ``loop_is_running`` is the caller's process-table read (whether a
    ``work --loop`` or the watch is alive); ``restart_was_tried`` is the
    caller's read of whether dev-org itself tried the restart before asking
    a person. Both facts are the caller's to gather; the core only combines
    them into the DEL-R59 decision.
    """
    if restart_was_tried and not loop_is_running:
        return StuckCase(
            LOOP_DOWN,
            "the loop stayed down after dev-org tried a restart",
        )
    return None


def standing_alarm_case(
    *,
    alarm_standing_s: float | None,
    bound_s: int,
) -> StuckCase | None:
    """The DEL-R59 case where one alarm has stood in the health view too long.

    ``alarm_standing_s`` is the caller's measure of how long the same alarm
    (BLOCKED, LOOP DOWN, MERGE SILENT, a holding claim, a broken session) has
    stood in the health view, or ``None`` when none stands. An alarm older
    than ``bound_s`` is one DEL-R59 asks a stronger engine to fix.
    """
    if alarm_standing_s is None or alarm_standing_s < bound_s:
        return None
    return StuckCase(
        STANDING_ALARM,
        f"an alarm has stood in the health view for over {_duration(bound_s)}",
    )


def unhealthy_loop_case(
    records: Sequence[Mapping[str, object]],
    *,
    now: datetime,
    window_s: int = REPEAT_WINDOW_S,
) -> StuckCase | None:
    """A standing alarm the loop raised itself: ``loop.unhealthy`` while its looks still fail (issue #827).

    The loop writes ``loop.unhealthy`` once after many failed looks in a row
    and never exits for it, so only the supervisor can act on it. It holds
    while that event is inside ``window_s`` and no ``loop.started`` came
    after it, since a fresh loop starts a fresh count.
    """
    unhealthy: Mapping[str, object] | None = None
    for record in records:
        event = record.get("event_type")
        if event == "loop.unhealthy":
            unhealthy = record
        elif event == "loop.started":
            unhealthy = None  # a fresh loop starts a fresh count
    if unhealthy is None:
        return None
    at = _event_time(unhealthy.get("occurred_at"))
    if at is None or now - at > timedelta(seconds=window_s):
        return None
    payload = unhealthy.get("payload")
    in_a_row = payload.get("in_a_row") if isinstance(payload, dict) else None
    return StuckCase(STANDING_ALARM, f"the loop reported itself unhealthy: {in_a_row} looks in a row failed")


# -- helpers ----------------------------------------------------------------


def _build_mandate(case: StuckCase, log_lines: tuple[str, ...], policy: EscalationPolicy) -> str:
    """The mandate handed to the engine: the evidence and the DEL-R59 instruction.

    The mandate opens with the kind, carries the evidence line and every log
    line the caller supplied (so the engine reads dev-org's own log), and ends
    with the standing instruction: fix the cause through a pull request or an
    issue, work in dev-org's own working copy, and stay within the time budget.
    """
    lines = [
        f"You are called because dev-org is stuck: {case.kind}.",
        f"Evidence: {case.evidence}",
    ]
    lines.extend(f"Log: {line}" for line in log_lines)
    lines.append(
        "Find the cause from this evidence and fix it through a pull request or an issue. "
        "Work in dev-org's own working copy. You have a time budget of "
        f"{_duration(policy.session_time_s)}. End instead of waiting when you need a person."
    )
    return "\n".join(lines)


def _start_of_day(state: EscalationState, now: datetime) -> EscalationState:
    """Today's count: a new day resets it, an old session's day is corrected."""
    day = now.astimezone().strftime("%Y-%m-%d")
    if state.day != day:
        state.day = day
        state.started_count = 0
        # A session recorded on a previous day is no longer active: time moved
        # on between looks, so a stale marker must not block a fresh session.
        if state.active and state.started_at:
            try:
                started = datetime.fromisoformat(state.started_at)
            except ValueError:
                state.active = False
            else:
                if started.astimezone().date() != now.astimezone().date():
                    state.active = False
    return state


def _newest_merge(records: Sequence[Mapping[str, object]], now: datetime, bound_s: int) -> datetime | None:
    """The newest ``pr.merged`` moment, or None when one is inside the bound.

    A merge inside the bound returns its moment (the caller then knows the
    merge machinery is alive, so no stuck). A merge older than the bound, or
    none at all, returns None so the caller can raise the case.
    """
    newest: datetime | None = None
    for record in records:
        if record.get("event_type") != "pr.merged":
            continue
        at = _event_time(record.get("occurred_at"))
        if at is None:
            continue
        if newest is None or at > newest:
            newest = at
    if newest is None:
        return None
    return newest if (now - newest).total_seconds() <= bound_s else None


def _issue_number(task_id: str) -> str:
    """The bare issue number a ``t-GH-<n>`` task id names, or empty."""
    match = re.match(r"^t-GH-(\d+)$", task_id.strip())
    return match.group(1) if match else ""


def _event_time(value: object) -> datetime | None:
    """One log record's ``occurred_at`` as an aware datetime, or None."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None  # an unaware record is not evidence we can age
    return moment


def _duration(seconds: int) -> str:
    """``seconds`` as a short human duration (``45m``, ``2h``)."""
    if seconds % 3600 == 0:
        return f"{seconds // 3600}h"
    if seconds % 60 == 0:
        return f"{seconds // 60}m"
    return f"{seconds}s"


def _window_text(seconds: int) -> str:
    """The repeat window as ``6 hours`` for an evidence line."""
    hours = seconds // 3600
    if hours >= 1:
        return f"{hours} hour{'s' if hours != 1 else ''}"
    minutes = seconds // 60
    return f"{minutes} minute{'s' if minutes != 1 else ''}"


def _now_fn(value: Callable[[], datetime] | datetime | None) -> Callable[[], datetime]:
    """A callable clock from an explicit callable, an instant, or the wall clock."""
    if callable(value):
        return value
    if isinstance(value, datetime):
        fixed = value
        return lambda: fixed
    return lambda: datetime.now(UTC)


#: The closed outcomes a look can reach.
OUTCOMES: tuple[str, ...] = (
    NOT_STUCK,
    ALREADY_RUNNING,
    DAILY_CAP_REACHED,
    USAGE_LIMIT_REACHED,
    STARTED,
)


__all__ = [
    "ALREADY_RUNNING",
    "DAILY_CAP_REACHED",
    "LOOP_DOWN",
    "NOT_STUCK",
    "NO_MERGE",
    "OUTCOMES",
    "REPEATED_FAILURE",
    "REPEAT_WINDOW_S",
    "STANDING_ALARM",
    "STARTED",
    "USAGE_LIMIT_REACHED",
    "EscalationDecision",
    "EscalationPolicy",
    "EscalationProbe",
    "EscalationState",
    "EscalationStateStore",
    "Escalator",
    "StuckCase",
    "loop_down_case",
    "no_merge_case",
    "repeated_failure_case",
    "standing_alarm_case",
    "unhealthy_loop_case",
]
