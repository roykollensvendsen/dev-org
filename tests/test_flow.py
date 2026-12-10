"""Flow view: throughput measures pinned on a fixed event set (t-GH-258).

The report reads the Store port — tasks, attempts, wait conditions, and the
append-only event log — and every expect column a fixed set of those records
must produce, so a regression in any measure turns one assertion red. The
"unknown, never zero" rule is pinned too: a measure the log does not carry for
is reported as unknown and rendered as such, not as a zero.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.flow import FlowView
from dev_org.state.models import Attempt, CiWaitCondition, Event, Task
from dev_org.state.store import InMemoryStore

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def _task(task_id: str, *, status: str, created_at: datetime, priority: str = "P1") -> Task:
    return Task(
        id=task_id,
        organization_id="o-1",
        project_id="p-1",
        external_id=task_id,
        title=f"task {task_id}",
        priority=priority,
        status=status,
        created_at=created_at,
    )


def _attempt(task_id: str, *, status: str, started_at: datetime, ended_at: datetime | None = None) -> Attempt:
    return Attempt(
        id=f"a-{task_id}",
        task_id=task_id,
        status=status,
        started_at=started_at,
        ended_at=ended_at,
    )


def _ci_result(task_id: str, *, at: datetime, state: str = "failure") -> Event:
    return Event(
        id=f"ev-ci-{task_id}",
        event_type="ci.result",
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        source="gateway",
        occurred_at=at,
        recorded_at=at,
        payload={"state": state, "outcome": "resolved", "sha": "abc1"},
    )


def _conflict(task_id: str, *, at: datetime) -> Event:
    return Event(
        id=f"ev-conflict-{task_id}",
        event_type="task.progress",
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        attempt_id=f"a-{task_id}",
        source="acp",
        occurred_at=at,
        recorded_at=at,
        payload={"conflict": True, "note": "rebase of branch onto main conflicted"},
    )


def _wait(task_id: str, *, created_at: datetime, resolved: bool, stuck: bool = False) -> CiWaitCondition:
    return CiWaitCondition(
        id=f"w-{task_id}",
        task_id=task_id,
        repo="roykollensvendsen/dev-org",
        sha="abc1",
        check_name="checks",
        next_action="ready for merge",
        created_at=created_at,
        resolved=resolved,
        stuck=stuck,
        result="failure" if resolved else None,
        retry_count=1 if stuck else 0,
    )


def _fixed_store() -> InMemoryStore:
    """A deterministic store: one task per state plus the records that pin metrics."""
    store = InMemoryStore()
    base = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)

    store.save_task(_task("t-ready", status="Ready", created_at=base))
    store.save_task(_task("t-run", status="In progress", created_at=base))
    store.save_task(_task("t-wait", status="Waiting", created_at=base))
    store.save_task(_task("t-stuck", status="Waiting", created_at=base))
    store.save_task(_task("t-complete", status="Completed", created_at=base))

    store.save_attempt(_attempt("t-run", status="running", started_at=base + timedelta(minutes=10)))
    store.save_attempt(_attempt("t-wait", status="waiting", started_at=base + timedelta(minutes=10)))
    store.save_attempt(_attempt("t-stuck", status="waiting", started_at=base + timedelta(minutes=10)))
    # The single completed attempt pins lead time: order at 08:00, done at 08:45.
    store.save_attempt(
        _attempt(
            "t-complete",
            status="completed",
            started_at=base + timedelta(minutes=5),
            ended_at=base + timedelta(minutes=45),
        )
    )

    store.save_wait_condition(_wait("t-wait", created_at=base + timedelta(minutes=20), resolved=False))
    store.save_wait_condition(
        _wait(
            "t-stuck",
            created_at=base + timedelta(minutes=20),
            resolved=True,
            stuck=True,
        )
    )

    store.append_event(_conflict("t-run", at=base + timedelta(minutes=30)))
    store.append_event(_ci_result("t-stuck", at=base + timedelta(minutes=35)))

    return store


def test_flow_reports_every_metric_on_the_fixed_set() -> None:
    """Each throughput measure comes out of the fixed store exactly as built."""
    report = FlowView(store=_fixed_store(), now=NOW).report()

    assert report["queue"] == {
        "Ready": 1,
        "In progress": 1,
        "Waiting": 2,
        "Ready for reprocessing": 0,
        "Completed": 1,
        "Paused or ended": 0,
    }
    # Two in-flight attempts at once (t-run, t-wait, t-stuck now; t-complete
    # ran concurrently before it closed at 08:45).
    assert report["parallelism"] == {"currently_running": 3, "max_concurrent": 4}
    # One completed attempt, 45 minutes from order to delivery.
    assert report["lead_time_seconds"] == {
        "mean": 2700,
        "median": 2700,
        "samples": 1,
        "unknown": False,
    }
    assert report["conflicts"] == {"count": 1}
    # One still-waiting CI wait, one resolved and stuck wait that took 15 min.
    assert report["ci"] == {"currently_waiting": 1, "resolved": 1, "total_wait_seconds": 900}
    assert report["stuck"] == {"count": 1, "task_ids": ["t-stuck"]}


def test_flow_renders_a_two_line_human_summary() -> None:
    """Without --json the same numbers print as two digest lines."""
    view = FlowView(store=_fixed_store(), now=NOW)
    lines = view.summary(view.report())
    assert len(lines) == 2
    assert lines[0] == ("1 ready, 1 in progress, 2 waiting, 1 done; lead 2700s over 1 delivered")
    assert lines[1] == "max 4 concurrent; 1 conflict(s); CI 900s; 1 stuck"


def test_an_empty_log_is_unknown_not_zero() -> None:
    """A log with nothing in it reports no fabricated lead or CI wait time."""
    report = FlowView(store=InMemoryStore(), now=NOW).report()
    assert report["lead_time_seconds"] == {
        "mean": None,
        "median": None,
        "samples": 0,
        "unknown": True,
    }
    assert report["ci"]["total_wait_seconds"] is None
    lines = FlowView(store=InMemoryStore(), now=NOW).summary(report)
    assert "lead unknown" in lines[0]
    assert "CI unknown" in lines[1]


def test_missing_resolution_time_leaves_ci_total_unknown() -> None:
    """A resolved wait with no ci.result event cannot claim a wait time."""
    store = InMemoryStore()
    base = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    store.save_task(_task("t-x", status="Waiting", created_at=base))
    # Resolved, but no ci.result event accompanies it in the log.
    store.save_wait_condition(_wait("t-x", created_at=base + timedelta(minutes=5), resolved=True))
    report = FlowView(store=store, now=NOW).report()
    assert report["ci"] == {"currently_waiting": 0, "resolved": 1, "total_wait_seconds": None}


def _delivered(task_id: str, *, work: dict[str, object]) -> Event:
    """One ``loop.delivered`` event carrying a measured ``work`` (t-GH-501)."""
    return Event(
        id=f"ev-del-{task_id}",
        event_type="loop.delivered",
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        attempt_id=f"a-{task_id}",
        source="dev-org-loop",
        occurred_at=NOW,
        recorded_at=NOW,
        payload={"work": work},
    )


def test_flow_aggregates_delivered_work_from_the_prs() -> None:
    """The flow view sums commits and diff over the delivered PRs (t-GH-501).

    Two deliveries with two and one commits, and a +120/-30 and +9/-1 diff,
    read back as three commits and +129/-31 across 7 files. The 100
    ``task.progress`` poll rows that also ran contribute nothing: the measure
    is the PR's distinct commits, not the poll count.
    """
    store = InMemoryStore()
    store.append_event(
        _delivered("t-1", work={"commits": 2, "diff": {"files": 5, "additions": 120, "deletions": 30}})
    )
    store.append_event(
        _delivered("t-2", work={"commits": 1, "diff": {"files": 2, "additions": 9, "deletions": 1}})
    )
    report = FlowView(store=store, now=NOW).report()
    assert report["delivery"] == {
        "deliveries": 2,
        "commits": 3,
        "diff": {"files": 7, "additions": 129, "deletions": 31},
    }


def test_flow_with_no_delivered_work_is_unknown_never_zero() -> None:
    """A log with no measured delivery work reads unknown, not zero (t-GH-501)."""
    report = FlowView(store=InMemoryStore(), now=NOW).report()
    assert report["delivery"] == {
        "deliveries": 0,
        "commits": None,
        "diff": {"files": None, "additions": None, "deletions": None},
    }
