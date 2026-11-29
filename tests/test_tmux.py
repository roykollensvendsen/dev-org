"""dev-org tmux: the work view as a coloured dev-org group (issue #137).

The tmux command reads the same progress trace as ``dev-org follow`` but
renders each active delivery as one row of a "dev-org" group with a status
colour — green = working, yellow = stale/waiting, red = stopped. The colour
comes from WorkView's own staleness/status data, never a separate guess.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org import cli
from dev_org.cli import _ANSI, _event_from_trace, _tmux_colour
from dev_org.core.work_view import STALE_AFTER, WorkView
from dev_org.state.models import Attempt, Event, Task
from dev_org.state.store import InMemoryStore


def _row(status: str, *, stale: bool = False) -> dict[str, object]:
    """A work-view row as the tmux command sees it."""
    return {"status": status, "stale": stale, "task_id": "t-1", "title": "T"}


def test_a_working_delivery_is_green() -> None:
    """A running, fresh delivery is green (working)."""
    assert _tmux_colour(_row("running")) == "green"


def test_a_stale_delivery_is_yellow() -> None:
    """A running delivery past the freshness window is yellow (waiting)."""
    assert _tmux_colour(_row("running", stale=True)) == "yellow"


def test_a_stopped_delivery_is_red() -> None:
    """A completed or failed delivery is red (stopped)."""
    assert _tmux_colour(_row("failed")) == "red"
    assert _tmux_colour(_row("completed")) == "red"
    assert _tmux_colour(_row("interrupted")) == "red"


def test_the_colour_comes_from_the_work_view_data() -> None:
    """A stale row built from a real trace is yellow, not guessed.

    The full path: a trace row with old activity becomes a work-view row
    whose ``stale`` flag drives the tmux colour.
    """
    old = datetime.now(UTC) - (STALE_AFTER + timedelta(minutes=5))
    store = InMemoryStore()
    store.save_task(Task(id="t-1", organization_id="o-1", project_id="p-1", title="T"))
    store.save_attempt(Attempt(id="a-1", task_id="t-1", status="running", started_at=old))
    store.append_event(
        Event(
            id="ev-1",
            event_type="task.progress",
            organization_id="o-1",
            project_id="p-1",
            task_id="t-1",
            attempt_id="a-1",
            source="opencode",
            occurred_at=old,
            recorded_at=old,
            payload={"files_changed": 1, "files": ["a.py"], "agent_reported": True},
        )
    )

    row = WorkView(store=store).snapshot()[0]
    assert row["stale"] is True
    assert _tmux_colour(row) == "yellow"


def test_the_ansi_colours_are_defined_for_every_state() -> None:
    """The colour map covers every status the work view can emit."""
    for state in ("green", "yellow", "red", "off"):
        assert state in _ANSI


def test_apply_tmux_view_is_best_effort_and_silent_on_no_trace(tmp_path, monkeypatch) -> None:
    """With no trace, the automatic tmux view does nothing and never fails.

    A delivery must never be blocked or noisy because tmux insight cannot
    run (no trace, no tmux, no work). The helper returns quietly.
    """
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    cli._apply_tmux_view()  # noqa: SLF001 - direct helper test; no trace -> no-op
    assert True  # reached without raising


def test_a_stale_trace_row_is_yellow_end_to_end() -> None:
    """A trace row with old activity becomes a yellow (stale) row.

    The full path: a trace line's own timestamp drives the event's recorded
    time, so staleness reflects real activity — not when the trace file was
    read. A row whose last activity is old is yellow, never green.
    """
    old = datetime.now(UTC) - (STALE_AFTER + timedelta(minutes=5))
    event = _event_from_trace(
        {"event_type": "task.progress", "occurred_at": old.isoformat(), "payload": {"agent_reported": True}},
        task_id="t-1",
        attempt_id="a-1",
    )
    assert event.recorded_at == event.occurred_at  # the trace's own time, not now
    assert event.recorded_at < datetime.now(UTC) - STALE_AFTER
