"""Flow view: throughput measures pinned on a fixed event set (t-GH-258).

The report reads the Store port — tasks, attempts, wait conditions, and the
append-only event log — and every expect column a fixed set of those records
must produce, so a regression in any measure turns one assertion red. The
"unknown, never zero" rule is pinned too: a measure the log does not carry for
is reported as unknown and rendered as such, not as a zero.
"""

from __future__ import annotations

import ast
import pathlib
import types
from datetime import UTC, datetime, timedelta

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.observe.flow.flow import FlowView
from dev_org.core.observe.flow.flow import events as events_module
from dev_org.core.observe.flow.flow.events import CheckTime, check_time
from dev_org.entries.cli import cli_shell
from dev_org.entries.commands import flow as flow_cmd
from dev_org.foundation.state.models import Attempt, CiWaitCondition, Event, Task
from dev_org.foundation.state.store import InMemoryStore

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


STAGES_NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
STAGES_SINCE = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)


def _stage_event(task_id: str, event_type: str, *, at: datetime) -> Event:
    """One stage-move event, as the loop records it (t-GH-750)."""
    return Event(
        id=f"ev-{event_type}-{task_id}",
        event_type=event_type,
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        source="dev-org-loop",
        occurred_at=at,
        recorded_at=at,
    )


def _stages_store() -> InMemoryStore:
    """A deterministic log for ``flow --stages``: four known moves between stages.

    Two issues flow picked -> PR opened -> checks -> merged, one sits in
    ``picked`` and one waits on the operator; the period runs from local
    midnight 02 Dec to 12:00. The medians, the counts in a stage now, and the
    oldest of them are all pinned by the event times.
    """
    store = InMemoryStore()
    base = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
    for task_id in ("11", "12", "13", "14"):
        store.save_task(_task(task_id, status="Completed", created_at=base))
    # Two full deliveries: 18m and 16m in picked, 8m and 4m in PR opened,
    # 5m and 5m in checks, merged at 08:31 and 08:30.
    store.append_event(_stage_event("11", "delivery.picked", at=base + timedelta(hours=8)))
    store.append_event(_stage_event("11", "pr.opened", at=base + timedelta(hours=8, minutes=18)))
    store.append_event(_stage_event("11", "pr.checks", at=base + timedelta(hours=8, minutes=26)))
    store.append_event(_stage_event("11", "pr.merged", at=base + timedelta(hours=8, minutes=31)))
    store.append_event(_stage_event("12", "delivery.picked", at=base + timedelta(hours=8, minutes=5)))
    store.append_event(_stage_event("12", "pr.opened", at=base + timedelta(hours=8, minutes=21)))
    store.append_event(_stage_event("12", "pr.checks", at=base + timedelta(hours=8, minutes=25)))
    store.append_event(_stage_event("12", "pr.merged", at=base + timedelta(hours=8, minutes=30)))
    # #13 sits in picked since 08:10; #14 waits on the operator since 07:30.
    store.append_event(_stage_event("13", "delivery.picked", at=base + timedelta(hours=8, minutes=10)))
    store.append_event(_stage_event("14", "operator.asked", at=base + timedelta(hours=7, minutes=30)))
    return store


def test_stages_reports_one_row_per_stage_with_median_now_and_oldest() -> None:
    """``flow --stages`` reads each stage's median stay, count now, and oldest.

    Two deliveries give the picked median (17m over 18m and 16m), #13 is the
    one issue in ``picked`` now (the oldest, since 08:10), #14 waits on the
    operator, and the two merged issues leave the flow so ``merged`` reads
    unknown with nobody in it (CLI-R50, t-GH-750).
    """
    report = FlowView(store=_stages_store(), now=STAGES_NOW).stages(STAGES_SINCE)
    by_key = {row["key"]: row for row in report["stages"]}
    assert set(by_key) == {
        "ready",
        "picked",
        "pr_opened",
        "checks",
        "merged",
        "need_you",
        "merge_blocked",
        "waiting",
    }
    assert report["merged"] == 2
    assert by_key["ready"]["median_seconds"] is None
    assert by_key["ready"]["count_now"] == 0
    assert by_key["ready"]["oldest"] is None
    assert by_key["picked"]["median_seconds"] == 1020  # the median of 18m and 16m
    assert by_key["picked"]["count_now"] == 1
    assert by_key["picked"]["oldest"]["external_id"] == "13"
    assert by_key["picked"]["oldest"]["seconds"] == 13800
    assert by_key["pr_opened"]["median_seconds"] == 360  # the median of 8m and 4m
    assert by_key["pr_opened"]["count_now"] == 0
    assert by_key["checks"]["median_seconds"] == 300
    # Merged is terminal: the two issues leave the flow, so nobody is in it.
    assert by_key["merged"]["median_seconds"] is None
    assert by_key["merged"]["count_now"] == 0
    assert by_key["need_you"]["median_seconds"] is None  # #14 never left it
    assert by_key["need_you"]["count_now"] == 1
    assert by_key["need_you"]["oldest"]["external_id"] == "14"


def test_stages_a_stage_nobody_passed_is_unknown_never_zero() -> None:
    """A stage no issue passes reports unknown with nobody in it (CLI-R50)."""
    report = FlowView(store=_stages_store(), now=STAGES_NOW).stages(STAGES_SINCE)
    by_key = {row["key"]: row for row in report["stages"]}
    for untouched in ("waiting", "merge_blocked"):
        assert by_key[untouched]["median_seconds"] is None
        assert by_key[untouched]["count_now"] == 0
        assert by_key[untouched]["oldest"] is None


def test_stages_renders_a_row_per_stage_and_names_the_oldest(monkeypatch, capsys) -> None:
    """``flow --stages`` prints the header, then one row per stage of CLI-R50.

    The command reads a known log and prints a row for every stage, marking a
    stage nobody passed as ``unknown`` and naming the oldest issue in a stage
    (CLI-E31). The period starts well before the log, so every measured move
    counts.
    """
    store = _stages_store()

    def avoid_real_store(*, read_only: bool) -> InMemoryStore:
        del read_only
        return store

    monkeypatch.setattr(flow_cmd.durable_store, "open_store", avoid_real_store)
    args = types.SimpleNamespace(json=False, stages=True, since="2021-12-01")
    assert flow_cmd.flow(args) == int(cli_shell.Exit.OK)
    lines = [line for line in capsys.readouterr().out.splitlines() if line]
    assert any(line.startswith("2 merged") for line in lines)
    header = next(line for line in lines if line.startswith("stage"))
    assert "median" in header
    assert "now" in header
    # The header plus the eight stages of CLI-R50.
    stage_labels = [
        "ready",
        "picked",
        "PR opened",
        "checks",
        "merged",
        "need you",
        "merge blocked",
        "waiting",
    ]
    stage_rows = [line for line in lines if any(line.startswith(label) for label in stage_labels)]
    assert len(stage_rows) == len(stage_labels)
    assert any(line.startswith("picked") and "13" in line for line in lines)
    assert any(line.startswith("need you") and "14" in line for line in lines)
    merge_blocked = next(line for line in lines if line.startswith("merge blocked"))
    assert "unknown" in merge_blocked


def test_merged_counts_prs_merged_in_the_period_only() -> None:
    """``--since`` bounds the merged count to the pull requests merged in it."""
    store = InMemoryStore()
    base = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
    store.append_event(_stage_event("1", "pr.merged", at=base + timedelta(hours=6)))  # in the period
    store.append_event(_stage_event("2", "pr.merged", at=base - timedelta(hours=1)))  # before it
    view = FlowView(store=store, now=STAGES_NOW)
    assert view.report(since=base)["merged"] == 1
    assert view.report()["merged"] == 2  # no period: every merge counts


def _recorded_trace_store() -> InMemoryStore:
    """One recorded issue: picked, PR opened, a CI wait, checks, delivered, merged."""
    store = InMemoryStore()
    base = datetime(2026, 12, 2, 8, 0, tzinfo=UTC)
    store.save_task(_task("21", status="Completed", created_at=base))
    store.save_task(_task("22", status="Waiting", created_at=base))
    store.save_wait_condition(_wait("21", created_at=base + timedelta(minutes=20), resolved=True))
    store.save_wait_condition(_wait("22", created_at=base + timedelta(minutes=50), resolved=False))
    store.append_event(_stage_event("21", "delivery.picked", at=base))
    store.append_event(_stage_event("21", "pr.opened", at=base + timedelta(minutes=15)))
    waiting = _stage_event("21", "task.waiting", at=base + timedelta(minutes=20))
    waiting.payload["wait_condition"] = "ci:checks"
    store.append_event(waiting)
    store.append_event(_ci_result("21", at=base + timedelta(minutes=32)))
    store.append_event(_stage_event("21", "pr.checks", at=base + timedelta(minutes=33)))
    store.append_event(
        _delivered("21", work={"commits": 3, "diff": {"files": 4, "additions": 40, "deletions": 6}})
    )
    store.append_event(_stage_event("21", "pr.merged", at=base + timedelta(minutes=40)))
    store.append_event(_stage_event("22", "delivery.picked", at=base + timedelta(minutes=30)))
    store.append_event(_stage_event("22", "task.waiting", at=base + timedelta(minutes=50)))
    return store


def test_a_recorded_trace_keeps_the_stage_and_wait_sums_it_always_gave() -> None:
    """The sums for one recorded trace are pinned at what the code gave before its split (issue #2557)."""
    store = _recorded_trace_store()
    view = FlowView(store=store, now=STAGES_NOW)
    report = view.report()
    assert report["ci"] == {"currently_waiting": 1, "resolved": 1, "total_wait_seconds": 720}
    assert report["delivery"] == {
        "deliveries": 1,
        "commits": 3,
        "diff": {"files": 4, "additions": 40, "deletions": 6},
    }
    assert check_time(store.all_events()) == CheckTime(
        waits=1, median_seconds=720.0, p90_seconds=720.0, latest_seconds=720.0
    )
    stages = view.stages(STAGES_SINCE)
    assert stages["merged"] == 1
    rows = {row["key"]: row for row in stages["stages"]}
    assert [rows[key]["median_seconds"] for key in ("ready", "picked", "pr_opened", "checks", "waiting")] == [
        None,
        1050,
        300,
        420,
        780,
    ]
    assert rows["waiting"]["count_now"] == 1
    assert rows["waiting"]["oldest"] == {
        "external_id": "22",
        "seconds": 11400,
        "entered_at": datetime(2026, 12, 2, 8, 50, tzinfo=UTC),
    }
    assert rows["merged"]["count_now"] == 0


def test_no_flow_event_function_is_over_complexity_ten() -> None:
    """Every function that sums the flow view stays at complexity 10 or less (issue #2557)."""
    source = pathlib.Path(events_module.__file__).read_text(encoding="utf-8")
    functions = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)]
    over = [node.name for node in functions if complexity(node) > 10]
    assert over == []
