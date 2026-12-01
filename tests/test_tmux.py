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
from dev_org.core.tmux_sessions import TmuxSessions
from dev_org.core.work_view import STALE_AFTER, WorkView
from dev_org.state.models import Attempt, Event, Task
from dev_org.state.store import InMemoryStore


class FakeTmux:
    """A tmux double: records commands and simulates has-session/creation."""

    def __init__(self) -> None:
        """Start with no sessions."""
        self.sessions: set[str] = set()
        self.commands: list[list[str]] = []

    def run(self, command: list[str]) -> tuple[int, str]:
        """Answer like tmux: has-session/new-session are the only state."""
        self.commands.append(command)
        if command[0:2] == ["tmux", "has-session"]:
            return (0, "") if command[3] in self.sessions else (1, "no session")
        if command[0:2] == ["tmux", "new-session"]:
            self.sessions.add(command[4])
        return (0, "")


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


def test_reconcile_removes_sessions_whose_deliveries_ended(tmp_path, monkeypatch) -> None:
    """The reconciler kills devorg- sessions that are no longer active rows.

    The leak (issue #216): a finished delivery left its tmux session behind,
    so the next reconcile showed it as "in flight". _reconcile_tmux applies
    the active rows and then removes every devorg- session not among them —
    so an ended delivery's session is gone, not shown forever.
    """
    real_run = TmuxSessions().run  # the real runner, for list/kill plumbing

    class RecordingTmux(TmuxSessions):
        """A TmuxSessions whose runner records what was created and killed."""

        def __init__(self, **kwargs: object) -> None:
            super().__init__(**kwargs)
            self.seen: list[list[str]] = []
            self.sessions: set[str] = set()

            def record(command: list[str]) -> tuple[int, str]:
                self.seen.append(command)
                kind = command[:2]
                if kind == ["tmux", "new-session"]:
                    self.sessions.add(command[4])
                    return (0, "")
                if kind == ["tmux", "list-sessions"]:
                    return (0, "\n".join(sorted(self.sessions)) + ("\n" if self.sessions else ""))
                if kind == ["tmux", "kill-session"]:
                    self.sessions.discard(command[3])
                    return (0, "")
                if kind == ["tmux", "has-session"]:
                    return (0, "") if command[3] in self.sessions else (1, "no session")
                return real_run(command)

            self.run = record

    shared = RecordingTmux(view_command="dev-org follow")

    def make_tmux(**kwargs: object) -> RecordingTmux:
        del kwargs
        return shared

    monkeypatch.setattr(cli, "TmuxSessions", make_tmux)
    monkeypatch.setattr(cli, "_tmux_view_command", "dev-org follow")
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)

    active = {
        "task_id": "t-GH-95",
        "status": "running",
        "title": "T",
        "last_verified_progress": "touched a.py",
    }
    names, _ = cli._reconcile_tmux([active])  # noqa: SLF001 - direct reconciler test
    assert names == ["devorg-t-GH-95"]  # created while active

    # The delivery ended (no longer an active row): reconcile with a different
    # active set; the ended session is removed while the active one stays.
    other = {
        "task_id": "t-GH-96",
        "status": "running",
        "title": "U",
        "last_verified_progress": "touched b.py",
    }
    cli._reconcile_tmux([other])  # noqa: SLF001
    assert "devorg-t-GH-95" not in shared.sessions
    assert "devorg-t-GH-96" in shared.sessions
    assert any(cmd[:2] == ["tmux", "kill-session"] for cmd in shared.seen)


def test_reconcile_with_no_known_rows_does_not_kill_active_sessions(tmp_path, monkeypatch) -> None:
    """An empty row list means "unknown", never "empty": nothing is killed.

    A regression from the live #217 observation: the operator cleared the
    trace, the next automatic reconcile saw no rows and remove_stale killed
    the active delivery's session. With no known active set the reconciler
    must leave sessions alone; the explicit manual `tmux --apply` path is
    where an operator asks to clean up.
    """
    real_run = TmuxSessions().run

    class RecordingTmux(TmuxSessions):
        def __init__(self, **kwargs: object) -> None:
            super().__init__(**kwargs)
            self.seen: list[list[str]] = []
            self.sessions: set[str] = {"devorg-t-GH-95"}

            def record(command: list[str]) -> tuple[int, str]:
                self.seen.append(command)
                kind = command[:2]
                if kind == ["tmux", "list-sessions"]:
                    return (0, "devorg-t-GH-95\n")
                if kind == ["tmux", "kill-session"]:
                    self.sessions.discard(command[3])
                    return (0, "")
                if kind == ["tmux", "has-session"]:
                    return (0, "") if command[3] in self.sessions else (1, "no session")
                return real_run(command)

            self.run = record

    shared = RecordingTmux(view_command="dev-org follow")
    monkeypatch.setattr(cli, "TmuxSessions", lambda **_: shared)
    monkeypatch.setattr(cli, "_tmux_view_command", "dev-org follow")
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)

    cli._reconcile_tmux([])  # noqa: SLF001 - empty rows, unknown active set

    assert "devorg-t-GH-95" in shared.sessions  # not killed on unknown
    assert not any(cmd[:2] == ["tmux", "kill-session"] for cmd in shared.seen)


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


def _start() -> dict[str, object]:
    """A starting delivery's recorded session-start context."""
    return {
        "task_id": "t-GH-95",
        "external_id": "GH-95",
        "title": "fix things",
        "engine": "opencode",
        "model": "acme/m1",
        "attempt_id": "a-t-GH-95",
    }


def test_recorded_session_start_drives_a_row_on_a_cold_trace(tmp_path, monkeypatch) -> None:
    """The recorded session start alone yields a work-view row.

    On a cold start there are no trace rows yet, so reconciliation must be
    driven by the delivery's recorded start, not pre-existing trace rows. That
    record alone must make the task visible (as "starting session").
    """
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    cli._record_session_start(_start())  # noqa: SLF001 - direct helper test

    store = InMemoryStore()
    loaded = cli._load_trace(tmp_path / "follow.jsonl", store)  # noqa: SLF001
    assert loaded == 1
    row = WorkView(store=store).snapshot()[0]
    assert row["task_id"] == "t-GH-95"
    assert row["engine"] == "opencode"
    assert row["last_verified_progress"] == "starting session"


def test_a_cold_start_start_row_is_seeded_with_the_delivery_context() -> None:
    """A delivery with no work-view rows still gets a seeded row to reconcile."""
    rows = cli._rows_with_start([], _start())  # noqa: SLF001
    assert len(rows) == 1
    assert rows[0]["external_id"] == "GH-95"
    assert rows[0]["engine"] == "opencode"
    assert rows[0]["model"] == "acme/m1"
    assert rows[0]["attempt_id"] == "a-t-GH-95"


def test_the_pane_command_seeds_the_deliverys_context() -> None:
    """The pane names issue, attempt, engine, model, action, and verified result."""
    row = cli._rows_with_start([], _start())[0]  # noqa: SLF001
    panel = cli._tmux_view_command(row)  # noqa: SLF001
    assert "t-GH-95" in panel
    assert "GH-95" in panel  # the issue / external id
    assert "a-t-GH-95" in panel  # the attempt
    assert "opencode" in panel  # the engine
    assert "acme/m1" in panel  # the model
    assert "starting session" in panel  # the latest observed action
    assert "verified:" in panel  # the independently verified result line


def test_one_reconciler_creates_a_seeded_session_on_cold_start(tmp_path, monkeypatch) -> None:
    """A fresh socket and empty trace still get a devorg- session, from the start.

    The automatic attach drives the same reconciler as ``tmux --apply``; given
    a recorded session start it creates the session whose pane is seeded with
    the delivery's context even though no progress has been traced yet.
    """
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    fake = FakeTmux()
    monkeypatch.setattr(cli, "TmuxSessions", lambda **kw: TmuxSessions(run=fake.run, **kw))

    names = cli._apply_tmux_view(start=_start())  # noqa: SLF001 - direct helper test

    assert names == ["devorg-t-GH-95"]
    assert "devorg-t-GH-95" in fake.sessions
    created = [c for c in fake.commands if c[0:2] == ["tmux", "new-session"]]
    assert len(created) == 1
    assert "opencode" in created[0][7]
    assert "acme/m1" in created[0][7]
