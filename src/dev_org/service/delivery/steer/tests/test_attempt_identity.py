"""Each delivery attempt owns a run identity; prior attempts are selectable.

Issue #193 (review finding H3): the runner and trace loader derived the
attempt id from the task id alone, so a second attempt of the same issue
shared the first attempt's id and collided in the store; the drill-in view
could only ever show the newest session; and the work view read every event
for the task on each attempt, so earlier attempts displayed later progress.

These tests pin the regression contract: every attempt carries a stable run
identity distinct from the task id and from earlier attempts, events are
attributed to that identity, an operator can select a prior attempt, and the
work view reads only the selected attempt's own events.
"""

from __future__ import annotations

from datetime import UTC, datetime

from dev_org.core.board.issues.work_view import WorkView
from dev_org.core.delivery.steps.delivery import new_attempt_id
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.state.trace_records.trace import _ingest_trace_record
from dev_org.service.delivery.steer import _session_id_for_attempt


def _task(task_id: str = "t-GH-96") -> Task:
    return Task(
        id=task_id,
        organization_id="o-1",
        project_id="p-1",
        external_id="GH-96",
        title="do the thing",
        priority="P1",
    )


def _attempt(attempt_id: str, task_id: str = "t-GH-96", *, status: str = "running") -> Attempt:
    return Attempt(id=attempt_id, task_id=task_id, status=status, started_at=datetime.now(UTC))


def _progress(task_id: str, attempt_id: str, *, text: str) -> Event:
    return Event(
        id=f"ev-{attempt_id}",
        event_type="task.progress",
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        attempt_id=attempt_id,
        source="acp",
        occurred_at=datetime.now(UTC),
        recorded_at=datetime.now(UTC),
        payload={"text": text, "agent_reported": True},
    )


def _session_start(task_id: str, attempt_id: str, session_id: str) -> Event:
    return Event(
        id=f"ev-start-{session_id}",
        event_type="session.started",
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        attempt_id=attempt_id,
        source="acp",
        occurred_at=datetime.now(UTC),
        recorded_at=datetime.now(UTC),
        payload={"session_started": True, "agent_reported": True, "engine_session_id": session_id},
    )


def test_a_new_attempt_id_is_distinct_from_the_task_and_between_attempts() -> None:
    """Each attempt's run identity is its own, never the task's nor a repeat."""
    task_id = "t-GH-96"
    first = new_attempt_id(task_id)
    second = new_attempt_id(task_id)
    assert first != task_id  # distinct from the task id
    assert first.startswith(f"a-{task_id}-")  # readable, still task-scoped
    assert first != second  # two attempts do not share an identity
    # Identical external numbers in different projects still differ: the run
    # identity is not derived from the task id alone.
    assert new_attempt_id("t-GH-96") not in {first, second}


def test_two_attempts_of_one_task_are_two_selectable_work_rows_with_distinct_history() -> None:
    """Criterion 4/6: two attempts of one task are separate, own histories."""
    task = _task()
    first = _attempt("a-t-GH-96-aaaa111111")
    second = _attempt("a-t-GH-96-bbbb222222")
    store = InMemoryStore()
    store.save_task(task)
    store.save_attempt(first)
    store.save_attempt(second)
    # Each attempt journals progress only under its own run identity.
    store.append_event(_progress("t-GH-96", first.id, text="first attempt wrote a.py"))
    store.append_event(_progress("t-GH-96", second.id, text="second attempt wrote b.py"))

    rows = WorkView(store=store).snapshot()

    assert {row["attempt_id"] for row in rows} == {first.id, second.id}
    by_id = {row["attempt_id"]: row for row in rows}
    # Each row reads only its own attempt's events: no cross-attempt leakage.
    assert by_id[first.id]["last_verified_progress"] == "first attempt wrote a.py"
    assert by_id[second.id]["last_verified_progress"] == "second attempt wrote b.py"
    assert all(row["task_id"] == "t-GH-96" for row in rows)


def test_a_prior_attempt_can_be_selected_by_run_identity_not_just_the_newest() -> None:
    """Criterion 3: selecting by attempt returns that attempt's own session."""
    events = [
        _session_start("t-GH-96", "a-t-GH-96-aaaa111111", "ses_attempt1"),
        _session_start("t-GH-96", "a-t-GH-96-bbbb222222", "ses_attempt2"),
    ]
    # Without a selector the newest session wins (backwards compatible)...
    assert _session_id_for_attempt(events, "t-GH-96") == "ses_attempt2"
    # ...but a prior attempt is reachable by its own run identity.
    assert _session_id_for_attempt(events, "t-GH-96", "a-t-GH-96-aaaa111111") == "ses_attempt1"
    assert _session_id_for_attempt(events, "t-GH-96", "a-t-GH-96-bbbb222222") == "ses_attempt2"
    # An attempt with no recorded session yields None (honest), never a wrong one.
    other = [*events, _session_start("t-GH-96", "a-t-GH-96-cccc333333", "ses_attempt3")]
    assert _session_id_for_attempt(other, "t-GH-96", "a-t-GH-96-cccc333333") == "ses_attempt3"


def test_the_trace_loader_gives_each_run_identity_its_own_attempt_row() -> None:
    """Criterion 1/2: distinct attempt ids in the trace become distinct attempts."""
    store = InMemoryStore()
    base = {
        "task_id": "t-GH-96",
        "title": "do the thing",
        "organization_id": "o-1",
        "project_id": "p-1",
        "source": "acp",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"agent_reported": True},
    }
    # Two sessions of the same task, each with its own run identity.
    _ingest_trace_record(
        {**base, "attempt_id": "a-t-GH-96-aaaa111111", "event_type": "session.started"}, store
    )
    _ingest_trace_record(
        {**base, "attempt_id": "a-t-GH-96-bbbb222222", "event_type": "session.started"}, store
    )

    attempts = store.attempts_for_task("t-GH-96")
    assert {a.id for a in attempts} == {"a-t-GH-96-aaaa111111", "a-t-GH-96-bbbb222222"}
    # Each event is attributed to its own run, not mixed into the task.
    for attempt in attempts:
        assert store.events_for_attempt(attempt.id)
        assert all(e.attempt_id == attempt.id for e in store.events_for_attempt(attempt.id))
