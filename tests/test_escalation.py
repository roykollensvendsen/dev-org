"""When dev-org is stuck, it calls in a stronger engine (t-GH-729, DEL-R59).

The acceptance criteria: dev-org marks itself stuck from its own log in each
case DEL-R59 names; when stuck it starts one session in its own working copy
with the evidence and mandate and never a second while one runs, with a time
budget, a daily cap, and a usage limit that is reported not retried; and what
the session needs from a person reaches the operator as one notice naming the
action. The production engine (Claude Code) is always replaced here by a
recording stand-in, so the policy, the one-session limit and the notice are
proven without a live model.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org import service
from dev_org.core.escalation import (
    ALREADY_RUNNING,
    DAILY_CAP_REACHED,
    LOOP_DOWN,
    NO_MERGE,
    NOT_STUCK,
    REPEAT_WINDOW_S,
    REPEATED_FAILURE,
    STANDING_ALARM,
    STARTED,
    USAGE_LIMIT_REACHED,
    EscalationPolicy,
    EscalationProbe,
    EscalationState,
    Escalator,
    StuckCase,
    loop_down_case,
    no_merge_case,
    repeated_failure_case,
    standing_alarm_case,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


class MemoryStateStore:
    """A durable escalation-state store held in memory, like the real JSON store."""

    def __init__(self, state: EscalationState | None = None) -> None:
        self.state = state or EscalationState()

    def load(self) -> EscalationState:
        return EscalationState.from_dict(self.state.to_dict())

    def save(self, state: EscalationState) -> None:
        self.state = state


def make_escalator(
    *,
    started: list[str] | None = None,
    store: MemoryStateStore | None = None,
    policy: EscalationPolicy | None = None,
    usage_ok: Callable[[], bool] | None = None,
    now: datetime | Callable[[], datetime] | None = None,
) -> tuple[Escalator, list[str], MemoryStateStore]:
    """A test escalator whose start records each mandate; it never opens a session."""
    if started is None:
        started = []
    if store is None:
        store = MemoryStateStore()
    if now is None:
        now = NOW

    def start(mandate: str) -> object:
        started.append(mandate)
        return None

    esc = Escalator(
        start=start,
        store=store,
        policy=policy,
        usage_ok=usage_ok,
        now=now,
    )
    return esc, started, store


def record(event_type: str, *, task_id: str = "", occurred_at: datetime | None = None) -> dict[str, object]:
    """One trace record in the shape the detection reads."""
    return {
        "event_type": event_type,
        "task_id": task_id,
        "occurred_at": (occurred_at or NOW).isoformat(),
    }


# -- the four DEL-R59 stuck cases ------------------------------------------


def test_a_merge_silent_while_a_mergeable_pr_waits_is_stuck() -> None:
    """Nothing merged for the bound while a mergeable pull request waits (DEL-R59)."""
    # The newest merge is far older than the bound; a mergeable PR is open.
    records = [record("pr.merged", occurred_at=NOW - timedelta(hours=3))]
    case = no_merge_case(
        records,
        now=NOW,
        bound_s=60 * 60,
        has_mergeable_work=True,
    )
    assert case is not None
    assert case.kind == NO_MERGE
    assert "nothing merged" in case.evidence


def test_a_fresh_merge_or_no_mergeable_pr_is_not_this_case() -> None:
    """A merge inside the bound, or no mergeable PR, is not stuck for lack of merge."""
    fresh = no_merge_case(
        [record("pr.merged", occurred_at=NOW - timedelta(minutes=5))],
        now=NOW,
        bound_s=60 * 60,
        has_mergeable_work=True,
    )
    assert fresh is None
    no_pr = no_merge_case(
        [record("pr.merged", occurred_at=NOW - timedelta(hours=3))],
        now=NOW,
        bound_s=60 * 60,
        has_mergeable_work=False,
    )
    assert no_pr is None


def test_an_issue_that_fails_again_and_again_is_stuck() -> None:
    """One issue failing repeatedly inside the window is a stuck case (DEL-R59)."""
    records = [
        record("delivery.finished", task_id="t-GH-1304", occurred_at=NOW - timedelta(minutes=10)),
        record("delivery.finished", task_id="t-GH-1304", occurred_at=NOW - timedelta(minutes=20)),
        record("loop.failed", task_id="t-GH-1304", occurred_at=NOW - timedelta(minutes=30)),
    ]
    case = repeated_failure_case(records, now=NOW, attempts=3, window_s=REPEAT_WINDOW_S)
    assert case is not None
    assert case.kind == REPEATED_FAILURE
    assert "1304" in case.evidence
    assert "3 times" in case.evidence


def test_a_single_or_an_old_failure_is_not_the_repeat_case() -> None:
    """Fewer attempts, or a failure outside the window, is not repeated failure."""
    one = repeated_failure_case(
        [record("delivery.finished", task_id="t-GH-1304", occurred_at=NOW - timedelta(minutes=2))],
        now=NOW,
        attempts=3,
        window_s=REPEAT_WINDOW_S,
    )
    assert one is None
    old = repeated_failure_case(
        [
            record("delivery.finished", task_id="t-GH-1304", occurred_at=NOW - timedelta(hours=5)),
            record("delivery.finished", task_id="t-GH-1304", occurred_at=NOW - timedelta(hours=5, minutes=1)),
            record("delivery.finished", task_id="t-GH-1304", occurred_at=NOW - timedelta(hours=5, minutes=2)),
        ],
        now=NOW,
        attempts=3,
        window_s=60 * 60,
    )
    assert old is None


def test_the_loop_still_down_after_a_restart_is_stuck() -> None:
    """The loop down after dev-org tried a restart is a stuck case (DEL-R59)."""
    case = loop_down_case(loop_is_running=False, restart_was_tried=True)
    assert case is not None
    assert case.kind == LOOP_DOWN
    # A running loop — even one that restarted — is not this case.
    running = loop_down_case(loop_is_running=True, restart_was_tried=True)
    assert running is None


def test_a_standing_alarm_in_the_health_view_is_stuck() -> None:
    """One alarm older than the bound in the health view is a stuck case (DEL-R59)."""
    case = standing_alarm_case(alarm_standing_s=120, bound_s=60)
    assert case is not None
    assert case.kind == STANDING_ALARM
    fresh = standing_alarm_case(alarm_standing_s=30, bound_s=60)
    assert fresh is None
    none = standing_alarm_case(alarm_standing_s=None, bound_s=60)
    assert none is None


# -- the decision and the one-session limit --------------------------------


def test_not_stuck_starts_nothing() -> None:
    """A probe with no stuck case changes nothing and starts no session."""
    esc, started, _store = make_escalator()
    decision = esc.decide(EscalationProbe(case=None))
    assert decision.outcome == NOT_STUCK
    assert started == []


def test_stuck_starts_one_session_with_the_mandate_and_a_notice() -> None:
    """A stuck case starts one session, hands it the mandate, and writes a notice."""
    esc, started, store = make_escalator()
    case = StuckCase(LOOP_DOWN, "the loop stayed down after dev-org tried a restart")
    decision = esc.decide(EscalationProbe(case=case, log_lines=("loop stopped 09:00",)))
    assert decision.outcome == STARTED
    assert decision.started is True
    assert decision.case == LOOP_DOWN
    assert started == [decision.mandate]
    assert "the loop stayed down after dev-org tried a restart" in decision.mandate
    assert "Log: loop stopped 09:00" in decision.mandate
    # The one notice names the action the session takes, so the operator sees it.
    assert decision.notice
    assert "one stuck-repair session started" in decision.notice
    # The state records the active session, so a second cannot start now.
    assert store.state.active is True
    assert store.state.started_count == 1


def test_a_second_look_while_one_runs_starts_no_second_session() -> None:
    """DEL-R59's "never a second while one runs": an active session blocks the next."""
    esc, started, store = make_escalator()
    case = StuckCase(REPEATED_FAILURE, "issue #1 failed 4 times")
    first = esc.decide(EscalationProbe(case=case))
    assert first.started
    second = esc.decide(EscalationProbe(case=case))
    assert second.outcome == ALREADY_RUNNING
    assert started == [first.mandate]  # only one session was opened
    # Ending the session frees the slot: the next stuck look starts a fresh one.
    esc.end_session()
    assert store.state.active is False
    third = esc.decide(EscalationProbe(case=case))
    assert third.outcome == STARTED
    assert len(started) == 2


def test_ending_a_session_does_not_refund_the_daily_count() -> None:
    """Ending a session clears the active marker but keeps today's count."""
    esc, _started, store = make_escalator()
    esc.decide(EscalationProbe(case=StuckCase(LOOP_DOWN, "loop down")))
    started_before = store.state.started_count
    esc.end_session()
    assert store.state.active is False
    assert store.state.started_count == started_before


# -- the daily cap and the usage limit -------------------------------------


def test_the_daily_cap_is_reported_and_not_retried() -> None:
    """Once today's sessions reach the cap, a stuck look reports, never retries."""
    policy = EscalationPolicy(sessions_per_day=1)
    case = StuckCase(STANDING_ALARM, "an alarm stands in the health view")
    esc, started, _store = make_escalator(policy=policy)
    first = esc.decide(EscalationProbe(case=case))
    assert first.started
    # The session ends (the running one is allowed to finish) but keeps its
    # daily spend, so the next stuck look on the same day is capped out.
    esc.end_session()
    second = esc.decide(EscalationProbe(case=case))
    assert second.outcome == DAILY_CAP_REACHED
    assert "capped" in second.notice
    assert started == [first.mandate]  # no second session


def test_a_new_day_resets_the_cap() -> None:
    """A session the next calendar day starts again; the cap is per day."""
    clock = {"now": NOW}
    esc, started, _store = make_escalator(
        policy=EscalationPolicy(sessions_per_day=1), now=lambda: clock["now"]
    )
    case = StuckCase(LOOP_DOWN, "loop down")
    esc.decide(EscalationProbe(case=case))
    # The session ends (kept day's spend) and the same day, the cap holds.
    esc.end_session()
    capped = esc.decide(EscalationProbe(case=case))
    assert capped.outcome == DAILY_CAP_REACHED
    # The next calendar day resets the cap: a fresh session starts.
    clock["now"] = NOW + timedelta(days=1)
    second = esc.decide(EscalationProbe(case=case))
    assert second.outcome == STARTED
    assert len(started) == 2


def test_a_spent_usage_limit_is_reported_and_not_retried() -> None:
    """A spent subscription budget reports a session that does not start."""
    case = StuckCase(NO_MERGE, "nothing merged for over 1h")
    esc, started, _store = make_escalator(usage_ok=lambda: False)
    decision = esc.decide(EscalationProbe(case=case))
    assert decision.outcome == USAGE_LIMIT_REACHED
    assert "reported" in decision.notice.lower() or "spent" in decision.notice.lower()
    assert "no session starts" in decision.notice
    assert started == []


# -- the time budget -------------------------------------------------------


def test_the_time_budget_ends_a_long_running_session() -> None:
    """A session run past its budget is ended by the caller's poll."""
    policy = EscalationPolicy(session_time_s=45 * 60)
    esc, _started, store = make_escalator(policy=policy)
    esc.decide(EscalationProbe(case=StuckCase(LOOP_DOWN, "loop down")))
    assert store.state.active is True
    assert esc.budget_spent(NOW + timedelta(minutes=46)) is True
    assert esc.budget_spent(NOW + timedelta(minutes=10)) is False


def test_the_mandate_names_the_time_budget() -> None:
    """The mandate hands the engine its concrete time budget."""
    esc, started, _store = make_escalator(policy=EscalationPolicy(session_time_s=30 * 60))
    esc.decide(EscalationProbe(case=StuckCase(LOOP_DOWN, "loop down")))
    assert "30m" in started[0]


def test_the_default_session_time_budget_is_forty_five_minutes() -> None:
    """The standing DEL-R59 session budget defaults to a bounded 45 minutes."""
    assert EscalationPolicy().session_time_s == 45 * 60


# -- the one notice --------------------------------------------------------


def test_the_notice_for_the_already_running_case_names_the_action() -> None:
    """The one notice names the action: the running session finishes first."""
    esc, _started, _store = make_escalator()
    case = StuckCase(LOOP_DOWN, "loop down")
    esc.decide(EscalationProbe(case=case))
    second = esc.decide(EscalationProbe(case=case))
    assert second.outcome == ALREADY_RUNNING
    assert "already running" in second.notice
    assert "finishes before another starts" in second.notice


def test_state_round_trips_through_its_json_shape() -> None:
    """The durable escalation state survives a save/load; a missing value is default."""
    saved = EscalationState(active=True, started_at=NOW.isoformat(), started_count=2, day="2026-12-14")
    loaded = EscalationState.from_dict(saved.to_dict())
    assert loaded.active is True
    assert loaded.started_count == 2
    assert loaded.day == "2026-12-14"
    default = EscalationState.from_dict(None)
    assert default.active is False
    assert default.started_count == 0


# -- the service wiring: the loop's step reads the log and acts ------------


def _write_trace(lines: list[dict[str, object]]) -> None:
    """Append ``lines`` to the test's own trace, so the loop step reads them."""
    trace = service.CONFIG_DIR / "follow.jsonl"
    trace.parent.mkdir(parents=True, exist_ok=True)
    with trace.open("a", encoding="utf-8") as handle:
        for line in lines:
            handle.write(json.dumps(line) + "\n")


def _trace_record(event_type: str, *, task_id: str = "", minutes_ago: float = 0) -> dict[str, object]:
    """One trace record dated ``minutes_ago`` from the real wall clock."""
    return {
        "event_type": event_type,
        "task_id": task_id,
        "occurred_at": (datetime.now(UTC) - timedelta(minutes=minutes_ago)).isoformat(),
    }


def test_the_loop_step_marks_a_repeated_failure_stuck_and_starts_one_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The loop's escalation step reads the log, notices a stuck case, and calls in a session.

    The production engine start is replaced with a recording stand-in, so the
    wiring (trace -> probe -> decision -> one session started) is proven
    without a live model. The state records the active session, so a second
    look starts no second session.
    """
    mandates: list[str] = []

    def record_mandate(mandate: str) -> object:
        mandates.append(mandate)
        return None

    monkeypatch.setattr(service, "_escalation_start_session", record_mandate)
    _write_trace(
        [
            _trace_record("delivery.finished", task_id="t-GH-1305", minutes_ago=5),
            _trace_record("delivery.finished", task_id="t-GH-1305", minutes_ago=15),
            _trace_record("delivery.finished", task_id="t-GH-1305", minutes_ago=25),
        ]
    )
    outcome = service._loop_escalate("roykollensvendsen/dev-org")()  # noqa: SLF001
    assert outcome == STARTED
    assert len(mandates) == 1
    # The stand-in received the mandate charged with the evidence and the
    # DEL-R59 instruction.
    assert "repeated_failure" in mandates[0]
    assert "1305" in mandates[0]
    # The state records the active session, so one session runs at a time.
    state = service._EscalationJsonStore().load()  # noqa: SLF001
    assert state.active is True
    assert state.started_count == 1
    second = service._loop_escalate("roykollensvendsen/dev-org")()  # noqa: SLF001
    assert second == ALREADY_RUNNING
    assert len(mandates) == 1  # never a second while one runs


def test_the_stuck_notice_reaches_the_operator_through_the_log() -> None:
    """A stuck-repair start is journaled to the trace for the operator to read."""
    trace = service.CONFIG_DIR / "follow.jsonl"
    trace.parent.mkdir(parents=True, exist_ok=True)
    with trace.open("w", encoding="utf-8"):
        pass
    service._escalation_start_session("find the cause and fix it")  # noqa: SLF001
    text = trace.read_text(encoding="utf-8")
    assert "escalation.started" in text
    assert "find the cause and fix it" in text


def test_the_loop_step_writes_the_one_notice_the_operator_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The loop step surfaces the decision's one notice naming the action.

    DEL-R59's "one notice naming the action" must reach the operator, not stay
    trapped in the decision: the loop's escalation step writes the notice to
    the same trace ``dev-org log`` reads. The production engine start is
    replaced with a stand-in, so the wiring is proven without a live model.
    """
    trace = service.CONFIG_DIR / "follow.jsonl"
    trace.parent.mkdir(parents=True, exist_ok=True)
    with trace.open("w", encoding="utf-8"):
        pass

    def record_mandate(mandate: str) -> object:
        del mandate
        return None

    monkeypatch.setattr(service, "_escalation_start_session", record_mandate)
    monkeypatch.setattr(service, "_escalation_probe", lambda: EscalationProbe(case=None))
    outcome = service._loop_escalate("roykollensvendsen/dev-org")()  # noqa: SLF001
    # An un-stuck look writes no notice: a quiet loop stays quiet.
    assert outcome == NOT_STUCK
    assert "escalation.notice" not in trace.read_text(encoding="utf-8")

    # A stuck look writes the one notice naming the action.
    monkeypatch.setattr(
        service,
        "_escalation_probe",
        lambda: EscalationProbe(
            case=StuckCase(REPEATED_FAILURE, "issue #1306 failed 3 times in 6 hours"),
            log_lines=("delivery.finished t-GH-1306",),
        ),
    )
    outcome = service._loop_escalate("roykollensvendsen/dev-org")()  # noqa: SLF001
    assert outcome == STARTED
    records = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines() if line]
    notices = [r for r in records if r.get("event_type") == "escalation.notice"]
    assert len(notices) == 1
    assert "one stuck-repair session started" in notices[0]["payload"]["notice"]
    assert notices[0]["payload"]["outcome"] == STARTED
