"""Trial versions and replays ask only for the records they use.

Issue #2958: a candidate reads the active side's issues and nothing else, and
runs its own work on the records of the lifecycle. A replay adds the records
of the check waiter. Each test runs them on a stand-in that offers those
operations only, so reaching for another record fails with a missing operation.
"""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, get_protocol_members

from dev_org.core.board.loop.scheduler import ReadyTasks, Scheduler
from dev_org.core.generation.judge.evaluation import (
    ReconciliationPolicy,
    ReplayEvaluator,
    ReplayEvent,
    ReplayRecords,
)
from dev_org.core.generation.switch.candidate import CandidateEnvironment
from dev_org.core.merge.ci.ci_waiting import CiWaiter, CiWaitRecords
from dev_org.foundation.state.models import Task
from dev_org.foundation.state.store import InMemoryStore, TaskStore
from dev_org.model.board.lifecycle import IN_PROGRESS, LifecycleRecords

CORE = Path(__file__).resolve().parents[5] / "src" / "dev_org" / "core"
_START = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)


def _operations(*contracts: type) -> set[str]:
    """Every operation the contracts offer together."""
    return {name for contract in contracts for name in get_protocol_members(contract)}


def _only(kept: InMemoryStore, *contracts: type) -> Any:
    """A stand-in over ``kept`` with the operations of ``contracts`` and no others."""
    operations = {name: staticmethod(getattr(kept, name)) for name in _operations(*contracts)}
    return type("OnlyThese", (), operations)()


def _candidate(records: Any) -> CandidateEnvironment:
    """A candidate on ``records``, with the scheduler the caller builds over the same records."""
    return CandidateEnvironment(candidate_store=records, scheduler=Scheduler(store=records))


def _task(task_id: str, *, status: str = "Ready") -> Task:
    task = Task(id=task_id, organization_id="o-1", project_id="p-1", title=f"Fix {task_id}")
    task.status = status
    return task


def _names_used(source: str) -> set[str]:
    """Every name a source text imports, reads or reaches through a module."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.alias):
            names.add(node.name)
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    return names


class _EveryTwoMinutes:
    """A policy that asks for the check result every second minute."""

    def should_reconcile(self, *, since_last: timedelta) -> bool:
        return since_last >= timedelta(minutes=2)


def test_a_candidate_reads_the_active_side_through_issues_alone() -> None:
    active = InMemoryStore()
    for task in (_task("t-1"), _task("t-2", status="Waiting"), _task("t-3")):
        active.save_task(task)
    issues = _only(active, TaskStore)
    assert not hasattr(issues, "save_reservation")

    snapshot = _candidate(InMemoryStore()).start(active_store=issues)

    assert sorted(snapshot.active_ready_task_ids) == ["t-1", "t-3"]
    whole = _candidate(InMemoryStore()).start(active_store=active)
    assert snapshot == whole


def test_trials_and_replays_need_only_the_records_they_use() -> None:
    kept = InMemoryStore()
    kept.save_task(_task("t-1"))
    env = _candidate(_only(kept, LifecycleRecords, ReadyTasks))
    task = env.next_ready("p-1")
    assert task is not None
    reservation = env.dispatch_candidate(task)
    assert task.status == IN_PROGRESS
    assert kept.get_reservation(reservation.attempt_id) == reservation

    events = [
        ReplayEvent(occurred_at=_START, kind="task.waiting", task_id="t-1"),
        ReplayEvent(occurred_at=_START + timedelta(minutes=1), kind="ci.result", task_id="t-1"),
    ]
    policies: list[tuple[str, ReconciliationPolicy]] = [("every two minutes", _EveryTwoMinutes())]
    fewer = ReplayEvaluator(
        make_waiter=CiWaiter, make_store=lambda: _only(InMemoryStore(), LifecycleRecords, CiWaitRecords)
    )

    reports = fewer.replay(events=events, task=_task("t-1"), policies=policies)

    assert [report.wakeups_within_deadline for report in reports] == [1]
    assert reports == ReplayEvaluator(make_waiter=CiWaiter).replay(
        events=events, task=_task("t-1"), policies=policies
    )


def test_trials_and_replays_do_not_take_the_whole_store() -> None:
    assert "Store" in _names_used("from dev_org.foundation.state.store import Store")
    for name in ("generation/switch/candidate.py", "generation/judge/evaluation.py"):
        assert "Store" not in _names_used((CORE / name).read_text(encoding="utf-8")), name

    # The scheduler's one read is already among the lifecycle's operations.
    assert _operations(ReadyTasks) <= _operations(LifecycleRecords)
    assert _operations(ReplayRecords) == _operations(LifecycleRecords, CiWaitRecords)
    assert CandidateEnvironment.__init__.__annotations__["candidate_store"] == "LifecycleRecords"
    assert CandidateEnvironment.start.__annotations__["active_store"] == "TaskStore"
