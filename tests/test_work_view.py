"""WorkView: the event log is read, never maintained (specification 8.2).

The view reads attempts and events through the Store port and builds one row
per task: current status, the engine behind the latest agent-reported
progress, that progress, how long the task has been in its current state,
and whether the row is stale. Progress comes from the log — agent-reported
is labelled as such, never sold as a verified result — and rows with no
agent events carry no fabricated progress.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core import WorkView
from dev_org.core.work_view import STALE_AFTER
from dev_org.state.models import Attempt, Event, Task
from dev_org.state.store import InMemoryStore


def _store_with(pending: list[tuple[Attempt, list[Event]]]) -> InMemoryStore:
    """A store holding the given attempt/event pairs against their tasks."""
    store = InMemoryStore()
    for attempt, events in pending:
        store.save_task(
            Task(
                id=attempt.task_id,
                organization_id="o-1",
                project_id="p-1",
                external_id=attempt.task_id,
                title=f"task {attempt.task_id}",
                priority="P1",
            )
        )
        store.save_attempt(attempt)
        for event in events:
            store.append_event(event)
    return store


def _attempt(task_id: str, *, status: str = "running", started_at: datetime | None = None) -> Attempt:
    """An attempt, by default one that started just now."""
    return Attempt(
        id=f"a-{task_id}",
        task_id=task_id,
        status=status,
        started_at=started_at or datetime.now(UTC),
    )


def _progress(
    task_id: str, *, where: str, source: str = "acp", at: datetime | None = None, agent: bool = True
) -> Event:
    """A progress event for a task; agent-reported unless told otherwise.

    ``agent=False`` builds a same-source event the engine did *not* mark as
    its own claim, so the view must not treat it as progress.
    """
    payload: dict[str, object] = {"files_changed": 1, "files": [where]}
    if agent:
        payload["agent_reported"] = True
    return Event(
        id=f"ev-{task_id}-{where}",
        event_type="task.progress",
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        attempt_id=f"a-{task_id}",
        source=source,
        occurred_at=at or datetime.now(UTC),
        recorded_at=at or datetime.now(UTC),
        payload=payload,
    )


def test_the_work_view_lists_one_row_per_active_attempt() -> None:
    """Two running tasks become two rows, longest-idle first."""
    now = datetime.now(UTC)
    store = _store_with(
        [
            (
                _attempt("t-1", started_at=now - timedelta(minutes=10)),
                [_progress("t-1", where="src/x.py", at=now - timedelta(minutes=10))],
            ),
            (
                _attempt("t-2", started_at=now - timedelta(minutes=2)),
                [_progress("t-2", where="docs/y.md", at=now - timedelta(minutes=2))],
            ),
        ]
    )
    rows = WorkView(store=store).snapshot()
    assert [row["task_id"] for row in rows] == ["t-1", "t-2"]  # same priority, longest idle first
    assert all(row["status"] == "running" for row in rows)


def test_the_view_marks_agent_reported_progress_as_such() -> None:
    """The engine's own words are shown as agent-reported, not verified."""
    store = _store_with([(_attempt("t-1"), [_progress("t-1", where="src/a.py")])])
    row = WorkView(store=store).snapshot()[0]
    assert row["engine"] == "acp"
    assert row["progress_is_agent_reported"] is True
    assert row["last_verified_progress"] == "touched src/a.py"


def test_a_task_with_no_agent_events_carries_no_fabricated_progress() -> None:
    """No agent event means no progress claim, and no engine inferred."""
    store = _store_with([(_attempt("t-1"), [])])
    row = WorkView(store=store).snapshot()[0]
    assert row["last_verified_progress"] is None
    assert row["progress_is_agent_reported"] is False
    assert row["engine"] == ""


def test_a_verified_source_is_not_agent_reported() -> None:
    """A gateway/CI event is not an engine's own progress claim."""
    event = Event(
        id="ev-ci-1",
        event_type="ci.result",
        organization_id="o-1",
        project_id="p-1",
        task_id="t-1",
        attempt_id="a-t-1",
        source="gateway",  # a real service result, not an agent
        occurred_at=datetime.now(UTC),
        recorded_at=datetime.now(UTC),
        payload={"check": "checks", "status": "success"},
    )
    store = _store_with([(_attempt("t-1"), [event])])
    row = WorkView(store=store).snapshot()[0]
    assert row["progress_is_agent_reported"] is False
    assert row["last_verified_progress"] is None  # no agent progress to report


def test_an_unknown_engine_is_still_recognized_when_it_marks_its_work() -> None:
    """The view needs no engine-name register: the adapter's own flag suffices.

    A brand-new engine that no release has seen marks its progress
    ``agent_reported`` and the view shows it, even though the source name is
    only now appearing. This is the property that keeps a new adapter from
    requiring a change in core (ADR-DEV-012).
    """
    store = _store_with([(_attempt("t-1"), [_progress("t-1", where="m", source="brand-new-engine-v0")])])
    row = WorkView(store=store).snapshot()[0]
    assert row["engine"] == "brand-new-engine-v0"
    assert row["last_verified_progress"] == "touched m"


def test_source_without_the_flag_is_not_progress_even_from_a_known_engine() -> None:
    """Same engine name, no self-flag: not agent-reported (a verified result)."""
    store = _store_with([(_attempt("t-1"), [_progress("t-1", where="m", source="acp", agent=False)])])
    row = WorkView(store=store).snapshot()[0]
    assert row["progress_is_agent_reported"] is False
    assert row["last_verified_progress"] is None
    assert row["engine"] == ""  # no self-claimed progress, no engine inferred


def test_a_commit_the_engine_made_is_shown_as_progress() -> None:
    """A commit journaled by the engine appears as its own verified step.

    The ACP adapter journals commits the engine made itself (#117); the view
    shows the intent-first subject as the last verified progress.
    """
    event = Event(
        id="ev-commit-1",
        event_type="task.progress",
        organization_id="o-1",
        project_id="p-1",
        task_id="t-1",
        attempt_id="a-t-1",
        source="opencode",
        occurred_at=datetime.now(UTC),
        recorded_at=datetime.now(UTC),
        payload={
            "commit": "abc123",
            "commit_subject": "feat: shape issues into the export format",
            "agent_reported": True,
        },
    )
    store = _store_with([(_attempt("t-1"), [event])])
    row = WorkView(store=store).snapshot()[0]
    assert row["engine"] == "opencode"
    assert row["last_verified_progress"] == "committed: feat: shape issues into the export format"


def test_a_started_session_shows_starting_instead_of_nothing() -> None:
    """A session that just started is visible, not a black box (#118)."""
    event = Event(
        id="ev-session-1",
        event_type="session.started",
        organization_id="o-1",
        project_id="p-1",
        task_id="t-1",
        attempt_id="a-t-1",
        source="opencode",
        occurred_at=datetime.now(UTC),
        recorded_at=datetime.now(UTC),
        payload={"session_started": True, "agent_reported": True},
    )
    store = _store_with([(_attempt("t-1"), [event])])
    row = WorkView(store=store).snapshot()[0]
    assert row["last_verified_progress"] == "starting session"
    assert row["progress_is_agent_reported"] is True


def test_a_row_older_than_the_freshness_window_is_stale() -> None:
    """A task idle past STALE_AFTER is shown stale, never current (8.2)."""
    old = datetime.now(UTC) - (STALE_AFTER + timedelta(minutes=5))
    store = _store_with(
        [(_attempt("t-1", status="waiting", started_at=old), [_progress("t-1", where="f", at=old)])]
    )
    rows = WorkView(store=store).snapshot()[0]
    assert rows["stale"] is True
    assert rows["in_state_seconds"] > STALE_AFTER.total_seconds()
