"""dev-org tmux: the work view as a coloured dev-org group (issue #137).

The tmux command reads the same progress trace as ``dev-org follow`` but
renders each active delivery as one row of a "dev-org" group with a status
colour — green = working, yellow = stale/waiting, red = stopped. The colour
comes from WorkView's own staleness/status data, never a separate guess.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta, timezone

import pytest

from dev_org import cli
from dev_org.core.board.issues.work_view import STALE_AFTER, WorkView
from dev_org.core.observe.log.log import make_record
from dev_org.core.observe.views.views import overview, windows
from dev_org.core.run.sessions.tmux import TmuxSessions
from dev_org.entries.cli import cli_shell, cli_view
from dev_org.entries.commands import attach as _attach_cmd
from dev_org.entries.commands.tmux import _tmux_state
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.state.trace_event import event_from_trace
from dev_org.foundation.state.trace_records import trace as follow_trace
from dev_org.service import settings
from dev_org.service.loop import service, tmux_view


class FakeTmux:
    """A tmux double: records commands and simulates has-session/creation."""

    def __init__(self) -> None:
        """Start with no sessions."""
        self.sessions: set[str] = set()
        self.commands: list[list[str]] = []

    def run(self, command: list[str]) -> tuple[int, str]:
        """Answer like tmux: has-session/new-session are the only state."""
        self.commands.append(command)
        # Strip the dedicated-server prefix (``tmux -L <server>``, t-GH-688).
        if command[0:2] == ["tmux", "-L"]:
            command = ["tmux", *command[3:]]
        if command[0:2] == ["tmux", "has-session"]:
            return (0, "") if command[3] in self.sessions else (1, "no session")
        if command[0:2] == ["tmux", "new-session"]:
            self.sessions.add(command[4])
        return (0, "")


def _row(status: str, *, seconds: int = 0) -> dict[str, object]:
    """A work-view row as the tmux command sees it, in state for `seconds`."""
    return {"status": status, "in_state_seconds": seconds, "task_id": "t-1", "title": "T"}


def test_a_working_delivery_is_running() -> None:
    """A running, fresh delivery is the vocabulary's running."""
    assert _tmux_state(_row("running")) == "running"


def test_a_silent_delivery_is_quiet_after_ten_minutes() -> None:
    """A running delivery with no sign of life for ten minutes is quiet."""
    assert _tmux_state(_row("running", seconds=9 * 60)) == "running"
    assert _tmux_state(_row("running", seconds=10 * 60)) == "quiet"


def test_an_ended_delivery_keeps_its_own_state() -> None:
    """A failed attempt is failed; a completed one waits on its PR."""
    assert _tmux_state(_row("failed")) == "failed"
    assert _tmux_state(_row("interrupted")) == "failed"
    assert _tmux_state(_row("completed")) == "checking"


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
    assert _tmux_state(row) == "quiet"


def test_apply_tmux_view_is_best_effort_and_silent_on_no_trace(tmp_path, monkeypatch) -> None:
    """With no trace, the automatic tmux view does nothing and never fails.

    A delivery must never be blocked or noisy because tmux insight cannot
    run (no trace, no tmux, no work). The helper returns quietly.
    """
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    no_server = TmuxSessions(run=lambda _command: (1, "no server running"))
    monkeypatch.setattr(tmux_view, "TmuxSessions", lambda **_: no_server)
    tmux_view.apply_tmux_view()  # no trace -> no-op
    assert True  # reached without raising


def test_tmux_apply_without_tmux_gives_one_plain_line(tmp_path, monkeypatch, capsys) -> None:
    """Issue #357: with no tmux on the path, --apply says so in one line and exits 1.

    A rented cloud machine often has no tmux; a traceback there tells the
    owner nothing, so the command answers like ready-check does for gh.
    """
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)

    code = cli.main(["tmux", "--apply"])

    captured = capsys.readouterr()
    lines = [line for line in (captured.out + captured.err).splitlines() if line.strip()]
    assert code == 1
    assert len(lines) == 1, lines
    assert "tmux is not installed" in lines[0]
    assert "install" in lines[0].split("not installed", 1)[1]
    assert "Traceback" not in captured.err


def test_reconcile_removes_sessions_whose_deliveries_ended(tmp_path, monkeypatch) -> None:
    """The reconciler kills devorg- sessions that are no longer active rows.

    The leak (issue #216): a finished delivery left its tmux session behind,
    so the next reconcile showed it as "in flight". reconcile_tmux applies
    the active rows and then removes every devorg- session not among them —
    so an ended delivery's session is gone, not shown forever.
    """

    class RecordingTmux(TmuxSessions):
        """A TmuxSessions whose runner records what was created and killed."""

        def __init__(self, **kwargs: object) -> None:
            super().__init__(**kwargs)
            self.seen: list[list[str]] = []
            self.sessions: set[str] = set()

            def record(command: list[str]) -> tuple[int, str]:
                self.seen.append(command)
                # Strip the dedicated-server prefix (t-GH-688) before matching.
                if command[:2] == ["tmux", "-L"]:
                    command = ["tmux", *command[3:]]
                kind = command[:2]
                if kind == ["tmux", "new-session"]:
                    self.sessions.add(command[4])
                    return (0, "")
                if kind == ["tmux", "list-sessions"]:
                    fmt = command[3] if len(command) > 3 else None
                    if fmt == "#{session_name} #{@devorg_owned}":
                        lines = ["devorg-t-GH-95 1\n"]  # created by apply, so owned
                        return (0, "".join(lines))
                    return (0, "\n".join(sorted(self.sessions)) + ("\n" if self.sessions else ""))
                if kind == ["tmux", "kill-session"]:
                    # The target is exact (``=name``, TMUX-R26).
                    self.sessions.discard(command[3].removeprefix("="))
                    return (0, "")
                if kind == ["tmux", "has-session"]:
                    return (0, "") if command[3].removeprefix("=") in self.sessions else (1, "no session")
                return (0, "")  # never real tmux without its own socket (TMUX-R27)

            self.run = record

    shared = RecordingTmux(view_command="dev-org follow")

    def make_tmux(**kwargs: object) -> RecordingTmux:
        del kwargs
        return shared

    monkeypatch.setattr(tmux_view, "TmuxSessions", make_tmux)
    monkeypatch.setattr(tmux_view, "tmux_view_command", "dev-org follow")
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)

    active = {
        "task_id": "t-GH-95",
        "status": "running",
        "title": "T",
        "last_verified_progress": "touched a.py",
    }
    names, _ = tmux_view.reconcile_tmux([active])
    assert names == ["devorg-t-GH-95"]  # created while active

    # The delivery ended (no longer an active row): reconcile with a different
    # active set; the ended session is removed while the active one stays.
    other = {
        "task_id": "t-GH-96",
        "status": "running",
        "title": "U",
        "last_verified_progress": "touched b.py",
    }
    tmux_view.reconcile_tmux([other])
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

    class RecordingTmux(TmuxSessions):
        def __init__(self, **kwargs: object) -> None:
            super().__init__(**kwargs)
            self.seen: list[list[str]] = []
            self.sessions: set[str] = {"devorg-t-GH-95"}

            def record(command: list[str]) -> tuple[int, str]:
                self.seen.append(command)
                # Strip the dedicated-server prefix (t-GH-688) before matching.
                if command[:2] == ["tmux", "-L"]:
                    command = ["tmux", *command[3:]]
                kind = command[:2]
                if kind == ["tmux", "list-sessions"]:
                    return (0, "devorg-t-GH-95\n")
                if kind == ["tmux", "kill-session"]:
                    self.sessions.discard(command[3].removeprefix("="))
                    return (0, "")
                if kind == ["tmux", "has-session"]:
                    return (0, "") if command[3].removeprefix("=") in self.sessions else (1, "no session")
                return (0, "")  # never real tmux without its own socket (TMUX-R27)

            self.run = record

    shared = RecordingTmux(view_command="dev-org follow")
    monkeypatch.setattr(tmux_view, "TmuxSessions", lambda **_: shared)
    monkeypatch.setattr(tmux_view, "tmux_view_command", "dev-org follow")
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)

    tmux_view.reconcile_tmux([])  # empty rows, unknown active set

    assert "devorg-t-GH-95" in shared.sessions  # not killed on unknown
    assert not any(cmd[:2] == ["tmux", "kill-session"] for cmd in shared.seen)


def test_a_stale_trace_row_is_yellow_end_to_end() -> None:
    """A trace row with old activity becomes a yellow (stale) row.

    The full path: a trace line's own timestamp drives the event's recorded
    time, so staleness reflects real activity — not when the trace file was
    read. A row whose last activity is old is yellow, never green.
    """
    old = datetime.now(UTC) - (STALE_AFTER + timedelta(minutes=5))
    event = event_from_trace(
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
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    tmux_view.record_session_start(_start())

    store = InMemoryStore()
    loaded = follow_trace.load_trace(tmp_path / "follow.jsonl", store)
    assert loaded == 1
    row = WorkView(store=store).snapshot()[0]
    assert row["task_id"] == "t-GH-95"
    assert row["engine"] == "opencode"
    assert row["last_verified_progress"] == "starting session"


def test_a_cold_start_start_row_is_seeded_with_the_delivery_context() -> None:
    """A delivery with no work-view rows still gets a seeded row to reconcile."""
    rows = tmux_view._rows_with_start([], _start())  # noqa: SLF001
    assert len(rows) == 1
    assert rows[0]["external_id"] == "GH-95"
    assert rows[0]["engine"] == "opencode"
    assert rows[0]["model"] == "acme/m1"
    assert rows[0]["attempt_id"] == "a-t-GH-95"


def test_the_pane_command_seeds_the_deliverys_context() -> None:
    """The pane names issue, attempt, engine, model, action, and verified result."""
    row = tmux_view._rows_with_start([], _start())[0]  # noqa: SLF001
    panel = tmux_view.tmux_view_command(row)
    assert "t-GH-95" in panel
    assert "GH-95" in panel  # the issue / external id
    assert "a-t-GH-95" in panel  # the attempt
    assert "opencode" in panel  # the engine
    assert "acme/m1" in panel  # the model
    assert "starting session" in panel  # the latest observed action
    assert "verified:" in panel  # the independently verified result line


def test_cold_start_delivery_opens_no_tmux_until_the_operator_asks(tmp_path, monkeypatch) -> None:
    """A fresh socket and empty trace lay out nothing until the operator asks.

    TMUX-R32 — a starting delivery is an *automatic* path: it opens no tmux
    session or window and starts no view until the operator has asked (the one
    ``devorg`` session exists and is dev-org's). On a cold start no such
    session is open, so the seeded row that would drive a ``devorg-<task>``
    session is reconciled nowhere — the reconciler is gated, not the row.
    """
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    fake = FakeTmux()
    monkeypatch.setattr(tmux_view, "TmuxSessions", lambda **kw: TmuxSessions(run=fake.run, **kw))

    names = tmux_view.apply_tmux_view(start=_start())

    assert names == []
    assert fake.sessions == set()  # no devorg frame, no devorg-<task> session


# ---------------------------------------------------------------------------
# The delivery window (issue #410, TMUX-R10 to R19)
# ---------------------------------------------------------------------------

CET = timezone(timedelta(hours=1), "CET")
READ_AT = datetime(2026, 12, 2, 9, 31, tzinfo=CET)
_USED = {"engine_s": 600, "tokens": 1000, "money": None}


def _win_rec(event_type, payload, **overrides):
    """One log record for the window tests, at a story time held in UTC."""
    when = overrides.pop("when", "2026-12-02T08:21:00Z")
    return make_record(event_type, "example/shop", payload, occurred_at=when, **overrides)


def _picked(issue=13, *, when="2026-12-02T08:21:00Z", title="Prices show two decimals everywhere"):
    """A picked record naming the issue's title."""
    return _win_rec(
        "delivery.picked",
        {"title": title, "priority": 2, "reason": "highest_priority"},
        issue=issue,
        when=when,
        text=title,
        details=["why: priority 2, ready, depends on nothing open"],
    )


def _started(issue=13, *, attempt=1, when="2026-12-02T08:21:02Z", failures=0, model="deepseek-v4-flash"):
    """A started record: engine, model, node, its limit and its ends-by."""
    return _win_rec(
        "delivery.started",
        {
            "engine": "opencode",
            "model": model,
            "node": "local",
            "branch": f"devorg/{issue}-two-decimal-prices",
            "of": 3,
            "failures": failures,
            "ends_by": "2026-12-02T08:51:02Z",
            "kept": None,
            "engine_session": None,
        },
        issue=issue,
        attempt=attempt,
        when=when,
        text=f"attempt {attempt}: opencode, {model}, local",
    )


def _edited(issue, files, when, *, attempt=1):
    """One engine-claimed edit record."""
    return _win_rec(
        "work.edited",
        {"files": files},
        issue=issue,
        attempt=attempt,
        when=when,
        source="engine",
        claimed=("files",),
        text=files[0] if len(files) == 1 else f"{len(files)} files",
    )


def _committed(issue=13, *, when="2026-12-02T08:27:55Z", attempt=1):
    """Dev-org's own commit record: subject and file count."""
    return _win_rec(
        "work.committed",
        {
            "commit": "a" * 40,
            "subject": "fix: Format every price with two decimals",
            "files_changed": 4,
            "by": "dev-org",
        },
        issue=issue,
        attempt=attempt,
        when=when,
        text="fix: Format every price with two decimals (4 files)",
    )


def _story13():
    """#13 running at 09:31 CET, as TMUX-E6 draws it: a folded edit run included."""
    records = [_picked(), _started()]
    edit_times = [
        "2026-12-02T08:22:10Z",
        "2026-12-02T08:23:10Z",
        "2026-12-02T08:24:10Z",
        "2026-12-02T08:25:10Z",
        "2026-12-02T08:26:10Z",
        "2026-12-02T08:27:31Z",
    ]
    edit_files = [
        ["shop/templates/cart.html"],
        ["shop/templates/cart.html", "shop/prices.py"],
        ["shop/prices.py"],
        ["shop/checkout.py"],
        ["shop/templates/cart.html", "shop/totals.py"],
        ["shop/totals.py"],
    ]
    records.extend(_edited(13, files, when) for files, when in zip(edit_files, edit_times, strict=True))
    records.append(_committed())
    records.append(_edited(13, ["shop/templates/cart.html"], "2026-12-02T08:30:40Z"))
    return records


def _window(records, issue=13, *, width=40, height=19, **kwargs):
    """The delivery window of one issue at one size, read at the story time."""
    input_data = windows.DeliveryInput(
        records=records, issue=issue, width=width, height=height, read_at=READ_AT, **kwargs
    )
    return windows.render_delivery_window(input_data)


def test_the_delivery_window_renders_at_forty_columns() -> None:
    """TMUX-E6 row for row: eight header rows, log rows, needs bar on the last row."""
    assert _window(_story13()) == [
        "● #13 running                since 09:21",
        "Prices show two decimals everywhere",
        "attempt 1, 0 of 3 failed, ends by 09:51",
        "opencode, deepseek-v4-flash, local",
        "seen    09:30 edited …/cart.html",
        "checked 09:27 fix: Format every price w…",
        "next    engine turn, then local checks",
        "-- log ok, read 09:31:00 CET -----------",
        "09:21:00 picked",
        "  Prices show two decimals everywhere",
        "09:21:02 started",
        "  attempt 1: opencode, deepseek-v4-flas…",
        "09:22:10 edited",
        "  6 edits in 4 files, last at… (claimed)",
        "09:27:55 committed",
        "  fix: Format every price with two deci…",
        "09:30:40 edited",
        "  shop/templates/cart.html (claimed)",
        "-- #13 needs nothing from you ----------",
    ]


def test_the_same_window_renders_at_eighty_columns() -> None:
    """TMUX-E7: the same rows at 80 columns, one row per event, blanks above the bar."""
    lines = _window(_story13(), width=80)
    assert lines[0] == "● #13 running                                                        since 09:21"
    assert lines[4] == "seen    09:30 edited shop/templates/cart.html"
    assert lines[5] == "checked 09:27 committed fix: Format every price with two decimals (4 files)"
    assert lines[7].startswith("-- log ok, read 09:31:00 CET ")
    assert lines[8] == "09:21:00 picked        Prices show two decimals everywhere"
    assert lines[11] == "09:27:55 committed     fix: Format every price with two decimals (4 files)"
    assert lines[-1] == "-- #13 needs nothing from you --------------------------------------------------"
    assert all(cli_view.display_width(line) <= 80 for line in lines)


def test_no_row_wraps_at_any_width_from_forty() -> None:
    """No row passes its width, and the header order is the same at every width."""
    for width in (40, 41, 60, 79, 80, 120):
        lines = _window(_story13(), width=width, height=25)
        assert len(lines) == 25
        assert all(cli_view.display_width(line) <= width for line in lines), width
        assert lines[0].startswith("● #13 running")
        assert lines[1] == "Prices show two decimals everywhere"
        assert lines[2].startswith("attempt 1, 0 of 3 failed")
        assert lines[-1].startswith("-- #13 needs nothing from you")


def test_a_path_is_cut_at_the_left_and_claimed_is_never_cut() -> None:
    """A long path keeps its file name; ``(claimed)`` stands whole at the end."""
    records = [
        _picked(),
        _started(),
        _edited(13, ["shop/templates/cart/checkout.html"], "2026-12-02T08:30:40Z"),
    ]
    lines = _window(records)
    edited = [line for line in lines if line.endswith("(claimed)")]
    assert edited
    assert all(line.endswith("(claimed)") for line in edited)
    assert "  …/cart/checkout.html (claimed)" in edited
    assert lines[4] == "seen    09:30 edited …/checkout.html"


def test_a_branch_name_is_not_cut_like_a_path() -> None:
    """A branch is cut at the right, never at the left at its slash."""
    pushed = _win_rec(
        "branch.pushed",
        {"branch": "devorg/13-two-decimal-prices-everywhere", "commit": "b" * 40, "rebased_at": None},
        issue=13,
        attempt=1,
        when="2026-12-02T08:28:00Z",
        text="devorg/13-two-decimal-prices-everywhere",
    )
    lines = _window([_picked(), _started(), pushed])
    assert lines[5] == "checked 09:28 pushed devorg/13-two-deci…"


def test_seen_and_checked_come_from_different_events() -> None:
    """Seen is the engine's edit; checked is dev-org's commit — never copied."""
    lines = _window(_story13())
    assert lines[4].startswith("seen    09:30 edited")
    assert lines[5].startswith("checked 09:27 fix:")
    only_edit = _window([_picked(), _started(), _edited(13, ["a/b.py"], "2026-12-02T08:25:00Z")])
    assert only_edit[4].startswith("seen    09:25 edited")
    assert only_edit[5] == "checked nothing yet"
    only_commit = _window([_picked(), _started(), _committed()])
    assert only_commit[4] == "seen    nothing yet"
    assert only_commit[5].startswith("checked 09:27")


def test_a_new_attempt_starts_seen_and_checked_again() -> None:
    """Attempt 2 has seen nothing itself yet, whatever attempt 1 claimed."""
    lines = _window(
        [
            _picked(),
            _started(),
            _edited(13, ["a/b.py"], "2026-12-02T08:25:00Z"),
            _started(attempt=2, when="2026-12-02T08:40:00Z", failures=0),
        ]
    )
    assert lines[2].startswith("attempt 2, 0 of 3 failed")
    assert lines[4] == "seen    nothing yet"
    assert lines[5] == "checked nothing yet"


def test_unknowns_read_unknown_and_a_true_nothing_reads_nothing_yet() -> None:
    """No title, a ``default`` model, no start: each unknown stands in its place."""
    lines = _window([_started(model="default")])
    assert lines[1] == "title unknown"
    assert lines[3] == "opencode, model unknown, local"
    all_default = _win_rec(
        "delivery.started",
        {
            "engine": "default",
            "model": "Default",
            "node": "default",
            "branch": "devorg/13-x",
            "of": 3,
            "failures": 0,
            "ends_by": "2026-12-02T08:51:02Z",
            "kept": None,
            "engine_session": None,
        },
        issue=13,
        attempt=1,
        when="2026-12-02T08:21:02Z",
        text="attempt 1: default, Default, default",
    )
    assert _window([all_default], width=80)[3] == "engine unknown, model unknown, node unknown"
    no_start = _window([_picked()])
    assert no_start[2] == "attempt unknown"
    assert no_start[3] == "engine unknown, model unknown, node unk…"
    wide = _window([_picked()], width=80)
    assert wide[3] == "engine unknown, model unknown, node unknown"


def test_the_truth_bar_names_ok_stale_and_unreachable() -> None:
    """``-- log <state>, read HH:MM:SS CET``: stale past fifteen seconds, down on failure."""
    ok = _window(_story13())
    assert ok[7] == "-- log ok, read 09:31:00 CET -----------"
    stale_last = READ_AT - timedelta(seconds=16)
    stale = _window(_story13(), last_good_read_at=stale_last)
    assert stale[7].startswith("-- log stale, read 09:30:44 CET")
    boundary = _window(_story13(), last_good_read_at=READ_AT - timedelta(seconds=15))
    assert boundary[7].startswith("-- log ok, read 09:30:45 CET")
    failed_since = datetime(2026, 12, 2, 9, 28, tzinfo=CET)
    last_good = datetime(2026, 12, 2, 9, 27, 58, tzinfo=CET)
    down = _window(
        _story13(),
        last_good_read_at=last_good,
        read_failed=True,
        failed_since=failed_since,
    )
    assert down[0] == "#13 view broken              since 09:28"
    assert down[4] == "seen    unknown since 09:28"
    assert down[5] == "checked unknown since 09:28"
    assert down[6] == "next    unknown since 09:28"
    assert down[7] == "-- log unreachable, read 09:27:58 CET --"
    assert "-- the view cannot read the log --------" in down
    assert "since 09:28. Only this view is affected:" in down
    assert "  dev-org doctor" in down


def test_oldest_log_rows_give_way_then_header_rows_in_order() -> None:
    """Give-way: log rows, then rows 7, 6, 5, 4, 3, 8 — never 1, 2 or the needs bar."""
    records = _story13()

    def present(*, height):
        return _window(records, height=height)

    ten = present(height=10)
    assert ten[8] == "earlier: dev-org log 13"
    assert not any("picked" in line for line in ten)
    nine = present(height=9)
    assert not any(line.startswith("next") for line in nine)
    assert nine[0].startswith("● #13 running")
    assert nine[1].startswith("Prices show")
    assert nine[-1].startswith("-- #13 needs nothing")
    eight = present(height=8)
    assert not any(line.startswith("checked") for line in eight)
    five = present(height=5)
    assert five[0].startswith("● #13 running")
    assert five[1].startswith("Prices show")
    assert five[2].startswith("-- log ok, read")
    assert not any(line.startswith(("seen", "checked", "next", "attempt")) for line in five)
    four = present(height=4)
    assert not any(line.startswith("-- log") for line in four)
    assert four[-1].startswith("-- #13 needs nothing")


def test_the_starting_line_and_the_in_place_frame() -> None:
    """A new pane shows ``#13 view starting``; a frame home-first adds no scrollback."""
    assert windows.starting_line(13) == "#13 view starting"
    assert windows.REDRAW_INTERVAL_S == 5
    lines = _window(_story13())
    frame = windows.in_place_frame(lines, clear=True)
    assert frame.startswith("\033[H\033[2J")
    assert frame.count("\n") == len(lines) - 1
    assert frame.endswith("\033[J")
    again = windows.in_place_frame(lines)
    assert again.startswith("\033[H")
    assert "\033[2J" not in again


def test_a_shorter_row_erases_the_longer_one_it_replaces() -> None:
    """Issue #5614: every row is erased before it is drawn, so no old words stay after it."""
    assert windows.in_place_frame(["2 need you", "read"]) == "\033[H\033[K2 need you\r\n\033[Kread\033[J"


def test_a_question_carries_its_options_until_it_is_answered() -> None:
    """TMUX-E13/R6: the ask sets ``@devorg_need`` and ``@waiting``; the answer clears both."""
    ask = _win_rec(
        "operator.asked",
        {
            "kind": "question",
            "asks": "\"Which payment provider should invoices use: the card provider's own "
            'invoice product, or a separate one?"',
            "read_first": None,
            "answer_with": 'dev-org answer 15 "<your answer>"',
        },
        issue=15,
        when="2026-12-02T07:50:00Z",
        text="question: Which payment provider?",
    )
    records = [
        _picked(issue=15, when="2026-12-02T07:49:00Z", title="Choose between card and invoice at checkout"),
        _started(issue=15, when="2026-12-02T07:49:30Z"),
        ask,
    ]
    lines = _window(records, issue=15)
    assert lines[0].startswith("? #15 needs you")
    assert lines[6] == "next    nothing until you answer"
    assert lines[-9] == "-- #15 needs you: a question -----------"
    assert '  dev-org answer 15 "<your answer>"' in lines
    assert "  dev-org transcript 15" in lines
    assert lines[-1] == "  dev-org transcript 15"
    assert windows.window_options(records, 15, read_at=READ_AT) == {
        "@devorg_need": "question",
        "@waiting": "box",
    }
    answered = _win_rec(
        "operator.answered",
        {"asked_event": ask.event_id, "kind": "question", "text": "the card provider", "by": "operator"},
        issue=15,
        when="2026-12-02T09:35:00Z",
        text="the operator answered",
    )
    assert windows.window_options([*records, answered], 15, read_at=READ_AT) == {}


def test_the_session_service_writes_and_clears_the_need_options() -> None:
    """TmuxSessions set/unsets the two options; a failed read leaves them alone."""
    ask = _win_rec(
        "operator.asked",
        {"kind": "question", "asks": '"Which way?"', "read_first": None, "answer_with": None},
        issue=15,
        when="2026-12-02T07:50:00Z",
    )
    records = [_started(issue=15), ask]
    sent: list[list[str]] = []

    def run(command):
        sent.append(command)
        return (0, "")

    service = TmuxSessions(run=run)
    assert service.apply_delivery_needs("@12", records, 15, read_at=READ_AT) == []
    # Window options (-w): without it tmux puts the need on the session, so
    # every window would read as waiting.
    assert ["tmux", "set-option", "-w", "-t", "=devorg:@12", "@devorg_need", "question"] in sent
    assert ["tmux", "set-option", "-w", "-t", "=devorg:@12", "@waiting", "box"] in sent
    sent.clear()
    answered = _win_rec(
        "operator.answered",
        {"asked_event": ask.event_id, "kind": "question", "text": "this", "by": "operator"},
        issue=15,
        when="2026-12-02T09:35:00Z",
    )
    assert service.apply_delivery_needs("@12", [*records, answered], 15, read_at=READ_AT) == []
    # tmux has no unset-option command: set-option -u is how an option goes.
    assert ["tmux", "set-option", "-w", "-u", "-t", "=devorg:@12", "@devorg_need"] in sent
    assert ["tmux", "set-option", "-w", "-u", "-t", "=devorg:@12", "@waiting"] in sent
    assert not any(command[1] == "unset-option" for command in sent)
    sent.clear()
    assert service.apply_delivery_needs("@12", records, 15, read_at=READ_AT, read_failed=True) == []
    assert sent == []


def test_a_failed_attempt_shows_why_and_what_follows() -> None:
    """TMUX-E10/R19: a fault of the work reads ``failed``, with its reason below the bar."""
    records = [
        _picked(
            issue=12,
            when="2026-12-02T08:12:05Z",
            title="An empty cart says so instead of showing a blank page",
        ),
        _started(issue=12, when="2026-12-02T08:15:00Z"),
        _win_rec(
            "pr.opened",
            {"pr": 22, "url": "https://example.invalid/pr/22", "draft": False, "labels": []},
            issue=12,
            attempt=1,
            when="2026-12-02T08:20:00Z",
            text="#22; waits for checks; no model runs",
        ),
        _win_rec(
            "pr.checks",
            {
                "pr": 22,
                "outcome": "failed",
                "passed": 5,
                "total": 6,
                "duration_s": 480,
                "failed": ["test_empty_cart_message"],
                "commit": "c" * 40,
            },
            issue=12,
            attempt=1,
            when="2026-12-02T08:28:00Z",
            text="PR #22: 1 test failed (test_empty_cart_message)",
        ),
        _win_rec(
            "delivery.finished",
            {
                "outcome": "failed",
                "reason": "pr_checks_failed",
                "duration_s": 420,
                "used": _USED,
                "kept": None,
                "next": "attempt 2 follows, 1 of 3 failed",
            },
            issue=12,
            attempt=1,
            when="2026-12-02T08:28:30Z",
            claimed=("used",),
            text="attempt 1 after 7m 00s: checks failed on PR #22: 1 test failed (test_empty_cart_message)",
        ),
    ]
    lines = _window(records, issue=12)
    assert lines[0].startswith("✗ #12 failed")
    assert lines[2] == "attempt 1, 1 of 3 failed, no model runs"
    assert lines[5].startswith("checked 09:28 CHECKS FAILED PR #22: 1 t…")
    assert lines[6] == "next    attempt 2 follows, 1 of 3 failed"
    assert "-- #12 needs nothing from you ----------" in lines
    assert "Attempt 1 failed: checks failed on PR" in lines
    assert "#22: 1 test failed" in lines
    assert "(test_empty_cart_message)." in lines


def test_an_attempt_ended_outside_the_work_waits_on_the_loop() -> None:
    """TMUX-E15/R19: no credit ends the attempt through no fault of it — ``waiting``."""
    records = [
        _picked(when="2026-12-02T08:21:00Z"),
        _started(when="2026-12-02T08:21:02Z"),
        _committed(when="2026-12-02T08:27:55Z"),
        _win_rec(
            "session.ended",
            {
                "duration_s": 728,
                "stop_reason": "no_credit",
                "ended_by": "dev-org",
                "commits": 1,
                "used": _USED,
            },
            issue=13,
            attempt=1,
            when="2026-12-02T08:33:10Z",
            claimed=("used",),
            text="turn ended after 12m 08s: no credit; 1 commit",
        ),
        _win_rec(
            "delivery.finished",
            {
                "outcome": "stopped",
                "reason": "no_credit",
                "duration_s": 728,
                "used": _USED,
                "kept": {"commits": 1, "uncommitted_files": 0},
                "next": "attempt 2 when the loop resumes",
            },
            issue=13,
            attempt=1,
            when="2026-12-02T08:33:10Z",
            claimed=("used",),
            text="attempt 1 after 12m 08s: no credit at the model provider",
        ),
        _win_rec(
            "loop.paused",
            {"reason": "no_credit", "resumes": "dev-org start"},
            when="2026-12-02T08:33:10Z",
            text="The model provider has no credit left; nothing new starts",
        ),
    ]
    lines = _window(records, height=21)
    assert lines[0].startswith("… #13 waiting")
    assert lines[2] == "attempt 1, 0 of 3 failed, no model runs"
    assert lines[6] == "next    attempt 2 when the loop resumes"
    assert "-- the loop needs you: it is paused ----" in lines
    assert "The model provider has no credit left." in lines
    assert "#13 keeps its work and waits." in lines
    assert "add credit at the provider, then:" in lines
    assert "  dev-org start" in lines
    assert windows.window_options(records, 13, read_at=READ_AT) == {}


def test_three_failed_attempts_need_the_operator() -> None:
    """Used-up attempts read needs you, of the kind stopped."""
    records = [_picked()]
    for attempt in (1, 2, 3):
        records.append(_started(attempt=attempt, when=f"2026-12-02T08:2{attempt}:00Z", failures=attempt - 1))
        records.append(
            _win_rec(
                "delivery.finished",
                {
                    "outcome": "failed",
                    "reason": "pr_checks_failed",
                    "duration_s": 60,
                    "used": _USED,
                    "kept": None,
                    "next": None,
                },
                issue=13,
                attempt=attempt,
                when=f"2026-12-02T08:2{attempt}:30Z",
                claimed=("used",),
                text=f"attempt {attempt} after 1m 00s: checks failed on PR #22",
            )
        )
    lines = _window(records, height=21)
    assert lines[0].startswith("? #13 needs you")
    assert lines[6] == "next    set aside: nothing more starts"
    assert any(line.startswith("-- #13 needs you: it stopped") for line in lines)
    assert windows.window_options(records, 13, read_at=READ_AT) == {
        "@devorg_need": "stopped",
        "@waiting": "box",
    }


def test_a_refusal_before_any_engine_opens_no_window() -> None:
    """Picked and refused, never started: no window, no need options."""
    refused = _win_rec(
        "delivery.refused",
        {"reason": "depends_on_open_issue", "detail": {"issue": 12}},
        issue=14,
        when="2026-12-02T08:20:00Z",
        text="it depends on #12, which is still open",
    )
    records = [_picked(issue=14, when="2026-12-02T08:19:00Z"), refused]
    assert windows.opens_window(records, 14) is False
    assert windows.opens_window([*records, _started(issue=14)], 14) is True
    assert windows.window_options(records, 14, read_at=READ_AT) == {}


def test_a_quiet_delivery_waits_for_a_sign_of_life() -> None:
    """TMUX-E14: quiet dates from the last sign of life and offers the command to look with."""
    quiet_at = datetime(2026, 12, 2, 9, 41, tzinfo=CET)
    records = [
        _picked(),
        _started(),
        _edited(13, ["shop/templates/cart.html"], "2026-12-02T08:30:40Z"),
        _win_rec(
            "delivery.quiet",
            {
                "silent_s": 600,
                "last_sign_at": "2026-12-02T08:30:40Z",
                "engine_alive": None,
                "ends_by": "2026-12-02T08:51:02Z",
            },
            issue=13,
            attempt=1,
            when="2026-12-02T08:40:40Z",
            text="no sign of life for 10m 00s; unknown whether the engine runs",
        ),
    ]
    lines = windows.render_delivery_window(
        windows.DeliveryInput(records=records, issue=13, width=40, height=19, read_at=quiet_at)
    )
    assert lines[0].startswith("‖ #13 quiet")
    assert lines[0].endswith("since 09:30")
    assert lines[6] == "next    wait for a sign of life"
    assert lines[-2] == "look, or wait"
    assert lines[-1] == "  dev-org transcript 13"
    assert windows.window_options(records, 13, read_at=quiet_at) == {}


def test_checking_and_a_stopped_loop_name_what_follows() -> None:
    """Checking waits on PR checks; running after the stop runs on, merging nothing."""
    opened = _win_rec(
        "pr.opened",
        {"pr": 22, "url": "https://example.invalid/pr/22", "draft": False, "labels": []},
        issue=13,
        attempt=1,
        when="2026-12-02T08:28:00Z",
        text="#22; waits for checks; no model runs",
    )
    checking = _window([_picked(), _started(), opened])
    assert checking[0].startswith("◷ #13 checking")
    assert checking[2].endswith("no model runs")
    assert checking[6] == "next    checks on PR #22, then merge"
    stopped = _win_rec(
        "loop.stopped",
        {"reason": "operator", "ran_s": 600, "last_event_at": "2026-12-02T08:26:10Z", "runs_on": [13]},
        when="2026-12-02T08:26:10Z",
        text="the operator asked",
    )
    running_on = _window([_picked(), _started(), stopped])
    assert running_on[6] == "next    runs on after the stop; no merge"


def test_a_command_too_wide_gives_way_to_show() -> None:
    """A command is never cut: wider than the pane, it gives way to ``dev-org show``."""
    ask = _win_rec(
        "operator.asked",
        {
            "kind": "question",
            "asks": '"Which way?"',
            "read_first": None,
            "answer_with": 'dev-org answer 15 "a very long answer that will not fit here at all"',
        },
        issue=15,
        when="2026-12-02T07:50:00Z",
    )
    lines = _window([_started(issue=15), ask], issue=15)
    assert "  dev-org show 15" in lines
    assert not any("very long answer" in line for line in lines)


def test_outside_text_is_drawn_without_escapes() -> None:
    """A title holding an escape sequence shows ``?`` there, never the sequence."""
    lines = _window([_picked(title="Bad \x1b[31mtitle"), _started()])
    assert "\x1b" not in "\n".join(lines)
    assert "Bad ?[31mtitle" in lines[1]


def test_a_partial_delivery_asks_for_a_split() -> None:
    """TMUX-E20: partial since yesterday, the split proposed, show then approve."""
    ask = _win_rec(
        "operator.asked",
        {
            "kind": "split",
            "asks": "Out of time with 2 of 4 criteria met (claimed). "
            "Proposed: #16 keeps criteria 1 and 2, and a new issue takes 3 and 4.",
            "read_first": "dev-org show 16",
            "answer_with": "dev-org approve 16",
        },
        issue=16,
        when="2026-12-01T15:40:00Z",
        text="split: Out of time",
    )
    records = [
        _picked(issue=16, when="2026-12-01T15:00:00Z", title="Orders can be exported as a spreadsheet"),
        _started(issue=16, when="2026-12-01T15:00:30Z"),
        _win_rec(
            "delivery.finished",
            {
                "outcome": "partial",
                "reason": "out_of_time",
                "duration_s": 1800,
                "used": _USED,
                "kept": {"commits": 1, "uncommitted_files": 0},
                "next": None,
                "criteria": {"met": 2, "of": 4},
            },
            issue=16,
            attempt=1,
            when="2026-12-01T15:40:00Z",
            claimed=("used", "criteria"),
            text="attempt 1 after 30m 00s: out of time, 2 of 4 criteria met",
        ),
        ask,
    ]
    lines = _window(records, issue=16, height=21)
    assert lines[0].startswith("◐ #16 partial")
    assert lines[0].endswith("since yesterday 16:40")
    assert lines[6] == "next    nothing until you approve"
    assert any(line.startswith("-- #16 needs you: a split") for line in lines)
    assert "read the proposed split" in lines
    assert "  dev-org show 16" in lines
    assert "then say yes" in lines
    assert lines[-1] == "  dev-org approve 16"
    assert windows.window_options(records, 16, read_at=READ_AT) == {
        "@devorg_need": "split",
        "@waiting": "box",
    }


def test_a_done_delivery_tells_seen_and_checked_apart() -> None:
    """TMUX-E18: the engine said done at 09:10; dev-org had proved it by 09:20."""
    records = [
        _picked(issue=11, when="2026-12-02T08:00:05Z", title="The cart total includes shipping"),
        _started(issue=11, when="2026-12-02T08:00:07Z"),
        _win_rec(
            "session.ended",
            {
                "duration_s": 643,
                "stop_reason": "finished",
                "ended_by": "engine",
                "commits": 2,
                "used": _USED,
            },
            issue=11,
            attempt=1,
            when="2026-12-02T08:10:00Z",
            claimed=("used",),
            text="turn ended after 10m 43s; 2 commits",
        ),
        _win_rec(
            "pr.merged",
            {
                "pr": 21,
                "merge_commit": "d" * 40,
                "by": "dev-org",
                "rule": "green_complete_unprotected",
                "approved_by": None,
            },
            issue=11,
            attempt=1,
            when="2026-12-02T08:20:02Z",
            text="PR #21 by dev-org",
        ),
        _win_rec(
            "issue.closed",
            {
                "pr": 21,
                "duration_s": 1197,
                "attempts": 1,
                "commits": 2,
                "board_state": "done",
                "used": _USED,
            },
            issue=11,
            attempt=1,
            when="2026-12-02T08:20:02Z",
            claimed=("used",),
            text="done in 19m 57s, 1 attempt; the board shows done",
        ),
    ]
    lines = _window(records, issue=11)
    assert lines[0].startswith("✓ #11 done")
    assert lines[4] == "seen    09:10 turn ended after 10m 43s;…"
    assert lines[5] == "checked 09:20 done in 19m 57s, 1 attemp…"
    assert lines[6] == "next    nothing: the delivery has ended"
    assert lines[-1].startswith("-- #11 needs nothing from you")


def test_an_approval_waits_for_the_operators_yes() -> None:
    """An approval ask: its bar, its next row and its options."""
    ask = _win_rec(
        "operator.asked",
        {
            "kind": "approval",
            "asks": "it changes a protected file (ci): .github/workflows/checks.yml",
            "read_first": None,
            "answer_with": "dev-org approve 12",
        },
        issue=12,
        when="2026-12-02T08:28:30Z",
    )
    records = [_started(issue=12), ask]
    lines = _window(records, issue=12)
    assert lines[6] == "next    nothing until you approve"
    assert any(line.startswith("-- #12 needs you: an approval") for line in lines)
    assert "  dev-org approve 12" in lines
    assert windows.window_options(records, 12, read_at=READ_AT) == {
        "@devorg_need": "approval",
        "@waiting": "box",
    }


def test_engine_done_moves_next_to_local_checks_then_push() -> None:
    """After ``engine done`` the engine turn is over: local checks, then push."""
    ended = _win_rec(
        "session.ended",
        {"duration_s": 600, "stop_reason": "finished", "ended_by": "engine", "commits": 1, "used": _USED},
        issue=13,
        attempt=1,
        when="2026-12-02T08:31:00Z",
        claimed=("used",),
        text="turn ended after 10m 00s; 1 commit",
    )
    lines = _window([_picked(), _started(), ended])
    # The turn has ended: no model runs, so row 3 drops its ends-by time.
    assert lines[2] == "attempt 1, 0 of 3 failed, no model runs"
    assert lines[6] == "next    local checks, then push"


def test_waiting_on_another_issue_names_it_in_next() -> None:
    """A stopped attempt waiting on a merge says which merge it waits for."""
    finished = _win_rec(
        "delivery.finished",
        {
            "outcome": "stopped",
            "reason": "files_overlap",
            "duration_s": 60,
            "used": _USED,
            "kept": None,
            "next": "attempt 2 when #12 merges",
        },
        issue=13,
        attempt=1,
        when="2026-12-02T08:25:00Z",
        claimed=("used",),
        text="attempt 1 after 1m 00s: it shares files with #12, which runs",
    )
    lines = _window([_picked(), _started(), finished])
    assert lines[0].startswith("… #13 waiting")
    assert lines[6] == "next    attempt 2 when #12 merges"


def test_an_ascii_pane_uses_ascii_marks_and_cuts() -> None:
    """Without UTF-8 the marks are ASCII and the cut is ``...`` (TMUX-R9)."""
    lines = _window(_story13(), utf8=False)
    assert lines[0].startswith("* #13 running")
    assert any(line.endswith("...") for line in lines)


def test_a_needs_block_too_tall_cuts_its_sentences_not_its_commands() -> None:
    """Still too tall: sentences give way to ``more:``, commands stand whole."""
    ask = _win_rec(
        "operator.asked",
        {
            "kind": "question",
            "asks": "\"Which payment provider should invoices use: the card provider's own "
            'invoice product, or a separate one?"',
            "read_first": None,
            "answer_with": 'dev-org answer 15 "<your answer>"',
        },
        issue=15,
        when="2026-12-02T07:50:00Z",
    )
    records = [_started(issue=15), ask]
    lines = _window(records, issue=15, height=10)
    assert len(lines) == 10
    assert lines[0].startswith("? #15 needs you")
    assert any(line.startswith("-- #15 needs you: a question") for line in lines)
    assert "more: dev-org show 15" in lines
    assert '  dev-org answer 15 "<your answer>"' in lines
    assert lines[-1] == "  dev-org transcript 15"


def test_a_tiny_pane_still_ends_on_a_whole_command() -> None:
    """Too tall for sentences and the blank: the commands stand, last row whole."""
    ask = _win_rec(
        "operator.asked",
        {"kind": "question", "asks": '"Which way?"', "read_first": None, "answer_with": None},
        issue=15,
        when="2026-12-02T07:50:00Z",
    )
    lines = _window([_started(issue=15), ask], issue=15, height=8)
    assert lines[0].startswith("? #15 needs you")
    assert "more: dev-org show 15" in lines
    assert lines[-2] == "read what led to it"
    assert lines[-1] == "  dev-org transcript 15"


def test_a_question_reads_first_what_the_log_names() -> None:
    """A question's ``read_first`` is its read command; no such field, the transcript."""
    ask = _win_rec(
        "operator.asked",
        {
            "kind": "question",
            "asks": '"Which way?"',
            "read_first": "dev-org show 15",
            "answer_with": 'dev-org answer 15 "<your answer>"',
        },
        issue=15,
        when="2026-12-02T07:50:00Z",
    )
    lines = _window([_started(issue=15), ask], issue=15)
    assert "read first" in lines
    assert "  dev-org show 15" in lines
    assert "  dev-org transcript 15" not in lines
    assert '  dev-org answer 15 "<your answer>"' in lines


def test_a_stopped_ask_reads_first_what_the_log_names() -> None:
    """A stopped delivery shows its ``read_first`` before the deliver command."""
    ask = _win_rec(
        "operator.asked",
        {
            "kind": "stopped",
            "asks": "it stopped: three attempts failed",
            "read_first": "dev-org show 13",
            "answer_with": "dev-org deliver 13",
        },
        issue=13,
        when="2026-12-02T08:33:10Z",
    )
    lines = _window([_started(issue=13), ask], issue=13)
    assert any(line.startswith("-- #13 needs you: it stopped") for line in lines)
    assert "read first" in lines
    assert "  dev-org show 13" in lines
    assert "  dev-org deliver 13" in lines


# ---------------------------------------------------------------------------
# The status line (issue #409, TMUX-R5, R7, R8, R9)
# ---------------------------------------------------------------------------


def _sw(name, mark="", *, current=False, stale=False, waits=False):
    """One window the status line draws, with its defaults for status/loop."""
    return windows.StatusWindow(name, mark, current=current, stale=stale, waits=waits)


def test_the_status_line_on_a_phone_in_window_13() -> None:
    """TMUX-E2: head, then rolls and the current window in brackets, at 40 columns."""
    line = windows.status_line(
        "2 need you",
        [
            _sw("status"),
            _sw("loop"),
            _sw("12", "◷"),
            _sw("13", "●", current=True),
            _sw("15", "?"),
            _sw("16", "◐"),
        ],
        width=40,
    )
    assert line == "2 need you status loop 12◷ [13●] 15? 16◐"


def test_the_status_line_at_eighty_columns_puts_devorg_at_the_right() -> None:
    """TMUX-E3: from 80 columns the session name stands at the right."""
    line = windows.status_line("2 need you", [_sw(_) for _ in ("status", "loop")], width=80)
    assert line.endswith("devorg")
    # devorg is right-aligned: padded in front to the client width.
    assert cli_view.display_width(line) == 80
    assert cli_view.display_width(line.split("devorg")[0].rstrip()) < 80


def test_a_stale_delivery_window_and_a_fresh_status_window_show_13_stale() -> None:
    """TMUX-E9: a stale view reads ``stale`` in place of its mark, window 0 not stale."""
    line = windows.status_line(
        "2 need you",
        [
            _sw("status", current=True),
            _sw("loop"),
            _sw("12", "◷"),
            _sw("13", "●", stale=True),
            _sw("15", "?"),
            _sw("16", "◐"),
        ],
        width=80,
    )
    assert "13 stale" in line
    assert "[status]" in line  # window 0 is current and not stale
    assert not line.startswith("STALE:")


def test_a_stale_status_window_starts_the_line_with_stale() -> None:
    """TMUX-R8: window 0 stale names it at the front of the line."""
    line = windows.status_line(
        "2 need you",
        [_sw("status", stale=True), _sw("loop", current=True), _sw("13", "●")],
        width=80,
    )
    assert line.startswith("STALE: 2 need you")


def test_the_status_line_on_empty_shows_only_the_role_windows() -> None:
    """TMUX-E12: a true zero, window 0 current, only status and loop."""
    line = windows.status_line("0 need you", [_sw("status", current=True), _sw("loop")], width=40)
    assert line == "0 need you [status] loop"


def test_a_stopped_loop_carries_no_mark_on_the_status_line() -> None:
    """TMUX-E19: ``loop stopped`` puts no mark on loop; the words say it."""
    line = windows.status_line(
        "loop stopped: 2 need you",
        [
            _sw("status", current=True),
            _sw("loop"),
            _sw("12", "◷"),
            _sw("13", "●"),
            _sw("15", "?"),
            _sw("16", "◐"),
        ],
        width=80,
    )
    assert "loop " in line
    assert "loop?" not in line
    assert line.rstrip().endswith("devorg")


def test_the_status_line_uses_ascii_marks_for_a_client_without_utf8() -> None:
    """TMUX-E21: each mark takes its ASCII form at the same width, alsac marks."""
    line = windows.status_line(
        "2 need you",
        [
            _sw("status"),
            _sw("loop"),
            _sw("12", "~"),
            _sw("13", "*", current=True),
            _sw("15", "?"),
            _sw("16", "%"),
        ],
        width=40,
    )
    assert line == "2 need you status loop 12~ [13*] 15? 16%"


def test_the_status_line_keeps_only_waiting_windows_when_too_wide() -> None:
    """TMUX-E22: a too-wide line keeps only the windows that wait on you."""
    line = windows.status_line(
        "LOOP PAUSED: 3 need you",
        [
            _sw("status"),
            _sw("loop", "?", waits=True),  # a pause that needs the operator
            _sw("12", "◷"),
            _sw("13", "●", current=True),  # waits on the loop, not on you
            _sw("15", "?", waits=True),
            _sw("16", "◐", waits=True),
        ],
        width=40,
    )
    assert line == "LOOP PAUSED: 3 need you loop? 15? 16◐"
    assert "[13●]" not in line  # window 13 is not among the kept windows


def test_outside_text_doubles_hashes_for_a_tmux_format() -> None:
    """TMUX-R7: a ``#`` in outside text is doubled so tmux never reads it."""
    assert windows.doubled("PR #22 merges") == "PR ##22 merges"
    assert windows.doubled("no hashes") == "no hashes"


def test_a_view_writes_state_mark_and_drawn_as_it_draws() -> None:
    """TMUX-R7/R8: a view writes its window's options as it draws, real clock."""
    sent: list[list[str]] = []

    def run(command):
        sent.append(command)
        return (0, "")

    service = TmuxSessions(run=run)
    assert service.write_window_drawn("@13", "running", "●", drawn_at=1796200260) == []
    assert ["tmux", "set-option", "-w", "-t", "=devorg:@13", "@devorg_state", "running"] in sent
    assert ["tmux", "set-option", "-w", "-t", "=devorg:@13", "@devorg_mark", "●"] in sent
    assert ["tmux", "set-option", "-w", "-t", "=devorg:@13", "@devorg_drawn", "1796200260"] in sent
    # The option is on this window only (-w), never global and never the operator's.
    assert not any("-g" in command for command in sent)
    assert not any(command[1:] == ["bind-key"] for command in sent)


def test_a_view_writes_the_real_clock_when_no_time_is_given() -> None:
    """TMUX-R8: without a fixture time, @devorg_drawn is the real epoch."""
    sent: list[list[str]] = []

    def run(command):
        sent.append(command)
        return (0, "")

    service = TmuxSessions(run=run)
    service.write_window_drawn("@13", "running", "●")
    drawn = next(command for command in sent if command[-2] == "@devorg_drawn")
    assert int(drawn[-1]) > 1700000000  # a real, recent epoch


def test_drawn_options_clean_control_characters_and_mark() -> None:
    """TMUX-R7: state and mark are drawn as ``?`` where they hold a control character."""
    sent: list[list[str]] = []

    def run(command):
        sent.append(command)
        return (0, "")

    service = TmuxSessions(run=run)
    service.write_window_drawn("@13", "runnin\x1b[31mg", "●", drawn_at=1796200260)
    state = next(command for command in sent if command[-2] == "@devorg_state")
    assert "?" in state[-1]
    assert "\x1b" not in state[-1]


def test_the_status_head_is_doubled_and_cleaned_on_the_session() -> None:
    """TMUX-R7: @devorg_head doubles hashes and cleans control chars, own session only."""
    sent: list[list[str]] = []

    def run(command):
        sent.append(command)
        return (0, "")

    service = TmuxSessions(run=run)
    assert service.install_status_line("  2 need you\x1b[0m #15") == []
    head = next(command for command in sent if command[-2] == "@devorg_head")
    assert head[-2:] == ["@devorg_head", "  2 need you?[0m ##15"]
    # The head is an option of the exact devorg session (-t =devorg:), never a global one.
    assert head[:4] == ["tmux", "set-option", "-t", "=devorg:"]
    assert not any("-g" in command for command in sent)
    assert not any(command[1:] == ["bind-key"] for command in sent)


# The overview window (window 0, TMUX-R13; TMUX-E4)
# ---------------------------------------------------------------------------


def _overview_lines() -> list[str]:
    """The full rows ``dev-org status`` prints at 40 columns for the story.

    The read line already names the second, as window 0 draws it. Twenty-one
    rows: four head rows, the four counted blocks with one issue each, and a
    NEEDS YOU block of two issues (TMUX-E4's words).
    """
    return [
        "2 need you",
        "example/shop, read 09:31:00 CET",
        "loop running; board, log, engine ok",
        "",
        "RUNNING 1 of 2",
        "  ● #13 running 9m of 30m",
        "CHECKING 1",
        "  ◷ #12 checking: pull request open",
        "NEXT 1 ready, 1 waiting",
        "  ○ #14 ready",
        "TODAY 1 merged, 0 failed, 0 partial",
        "  ✓ #11 done: 09:20",
        "",
        "NEEDS YOU 2",
        "◐ #16 Orders can be exported as a spreadsheet",
        "  partial: must be split",
        "  dev-org show 16",
        "  dev-org approve 16",
        "? #15 Choose between card and invoice at checkout",
        "  needs you: a question waits",
        '  dev-org answer 15 "<your answer>"',
    ]


def _overview(lines: list[str] | None = None, height: int = 21, *, read_at=None) -> list[str]:
    """The overview window of the story lines at one pane height."""
    return overview.render_overview(
        _overview_lines() if lines is None else lines, height=height, read_at=read_at
    )


def test_the_overview_shrinks_blocks_to_their_heading_in_order() -> None:
    """TMUX-R13: TODAY then NEXT then CHECKING then RUNNING give way to a heading.

    At 20 rows only TODAY's issue must go; at 19, NEXT's too; at 17 every
    counted block is a heading, and NEEDS YOU stands whole at every height.
    """
    twenty = _overview(height=20)
    assert len(twenty) == 20
    assert "TODAY 1 merged, 0 failed, 0 partial" in twenty
    assert "  ✓ #11 done: 09:20" not in twenty  # TODAY gave way first
    assert "  ○ #14 ready" in twenty  # NEXT still stands
    for line in ("RUNNING 1 of 2", "CHECKING 1", "NEXT 1 ready, 1 waiting"):
        assert line in twenty

    nineteen = _overview(height=19)
    assert "  ○ #14 ready" not in nineteen  # NEXT gave way next
    assert "  ◷ #12 checking: pull request open" in nineteen  # CHECKING still stands

    seventeen = _overview(height=17)
    assert "  ● #13 running 9m of 30m" not in seventeen  # RUNNING gave way last
    assert "NEEDS YOU 2" in seventeen
    for line in _overview_lines()[13:]:
        assert line in seventeen  # every NEEDS YOU line stands, none shortened


def test_the_overview_never_shortens_needs_you_before_the_blocks() -> None:
    """NEEDS YOU is the last to give way: the blocks shrink to headings first."""
    needs_lines = _overview_lines()[13:]
    for height in (21, 20, 18, 17):
        rows = _overview(height=height)
        assert all(line in rows for line in needs_lines), height
    # A taller needs-you block gives way only when every block is a heading.
    busy = [
        *_overview_lines(),
        "? #14 Yet another delivery wants in",
        "  needs you: a question waits",
    ]
    rows = _overview(busy, height=17)
    assert "  ● #13 running 9m of 30m" not in rows  # RUNNING still gave way first
    assert any("NEEDS YOU" in line for line in rows)


def test_the_overview_pads_to_the_pane_height() -> None:
    """A short overview returns exactly ``height`` rows, blanks at the end."""
    rows = _overview(height=25)
    assert len(rows) == 25
    assert rows[-1] == ""
    assert rows[0] == "2 need you"


def test_the_overview_names_the_seconds_in_the_read_line() -> None:
    """TMUX-R13: the read line carries seconds, so a stuck view shows itself."""
    assert overview.overview_read_line("example/shop", READ_AT) == "example/shop, read 09:31:00 CET"
    without_seconds = [line.replace(", read 09:31:00 CET", ", read 09:31 CET") for line in _overview_lines()]
    rows = overview.render_overview(without_seconds, height=30, read_at=READ_AT)
    assert rows[1] == "example/shop, read 09:31:00 CET"


def test_the_overview_needs_you_alone_too_tall_ends_with_and_more() -> None:
    """TMUX-R13: when NEEDS YOU alone cannot fit, whole needs give way to ``and N more``."""
    rows = _overview(height=12)
    assert len(rows) == 12
    assert "NEEDS YOU 2" in rows
    # Whole needs-you items are kept oldest first, never cut mid-item; the
    # left-out ones end the view with one row naming them.
    last = next(line for line in reversed(rows) if line)
    assert last == "and 2 more: dev-org status"
    assert "◐ #16 Orders can be exported" not in rows


# ---------------------------------------------------------------------------
# The delivery window's transcript pane (TMUX-R20, TMUX-E8)
# ---------------------------------------------------------------------------


def test_delivery_layout_splits_a_wide_window_with_an_eighty_column_left() -> None:
    """TMUX-E8: at 120 columns the window splits; the left stays exactly 80."""
    layout = windows.delivery_layout(120)
    assert layout.render_width == 80
    assert layout.transcript is True
    assert layout.transcript_width == 39  # 120 - 80 - the one dividing column


def test_delivery_layout_under_120_has_no_transcript() -> None:
    """TMUX-R20: from 80 to 119 the view draws 80 and leaves the rest empty."""
    for width in (80, 100, 119):
        layout = windows.delivery_layout(width)
        assert layout.transcript is False, width
        assert layout.render_width == 80, width


def test_delivery_layout_below_80_draws_its_own_width() -> None:
    """Under 80 columns there is no transcript and the view draws its own width."""
    layout = windows.delivery_layout(40)
    assert layout.render_width == 40
    assert layout.transcript is False
    assert layout.transcript_width == 0


# ---------------------------------------------------------------------------
# The window-0 / window-1 pane commands (TMUX-R13)
# ---------------------------------------------------------------------------


def test_window_1_runs_dev_org_log_follow() -> None:
    """Window 1's pane command is ``dev-org log --follow`` (TMUX-R13, TMUX-E5)."""
    assert tmux_view.log_window_command() == "dev-org log --follow"


def test_the_transcript_pane_command_names_the_issue() -> None:
    """A wide delivery window's right pane drills into the issue's transcript."""
    command = tmux_view._transcript_command(13)  # noqa: SLF001 - direct helper test
    assert "t-GH-13" in command
    assert "sleep 5" in command  # redrawn in place, at most every 5 seconds


def test_the_overview_pane_command_redraws_in_place() -> None:
    """Window 0's command is one ``dev-org status --watch`` process.

    The pane no longer wraps ``dev-org status`` in a ``while true`` shell loop
    that starts a fresh process (and re-reads the whole trace) every round;
    ``dev-org status --watch`` redraws the overview in place on its own cadence
    (t-GH-769).
    """
    command = tmux_view.overview_view_command()
    assert command == "dev-org status --watch"
    assert "while true" not in command
    assert "sleep 5" not in command


# ---------------------------------------------------------------------------
# dev-org attach (issue #412, TMUX-R21, R25, R28)
# ---------------------------------------------------------------------------


class _FakeAttachTmux:
    """A TmuxSessions double that records commands and simulates a private server.

    It answers has-session/show-options like a server with no ``devorg``
    session by default, so attach's reconcile can lay its own frame without a
    real terminal.
    """

    def __init__(self, *, devorg_present: bool = False, owned: bool = True) -> None:
        self.devorg_present = devorg_present
        self.owned = owned
        self.commands: list[list[str]] = []
        self.reconcile_calls: list[list[int]] = []

    def devorg_session_present(self) -> bool:
        return self.devorg_present

    def devorg_owned(self) -> bool:
        return self.owned

    def delivery_window_id(self, issue: int) -> str | None:  # noqa: ARG002 - a stub that never finds one
        return None

    def reconcile(self, issues):
        self.reconcile_calls.append(issues)
        return [], []

    def run(self, command):
        self.commands.append(command)
        return 0, ""


def _attach_namespace(issue: str | None = None) -> argparse.Namespace:
    """A parsed attach namespace, like the real parser builds."""
    return argparse.Namespace(command="attach", version=False, issue=issue)


def test_attach_refuses_without_tmux(monkeypatch) -> None:
    """TMUX-E11/R28: no tmux (or an old one) is exit 3, reported once."""

    def no_tmux() -> bool:
        return False

    monkeypatch.setattr(_attach_cmd, "tmux_available", no_tmux)
    with pytest.raises(cli_shell.CliError) as err:
        _attach_cmd.attach(_attach_namespace())
    assert err.value.exit == int(cli_shell.Exit.UNREACHABLE)
    assert "tmux is not installed" in err.value.message


def test_attach_rejects_an_argument_that_is_not_an_issue_number(monkeypatch) -> None:
    """A non-numeric argument after attach is typed wrongly (exit 2)."""

    def has_tmux() -> bool:
        return True

    monkeypatch.setattr(_attach_cmd, "tmux_available", has_tmux)
    with pytest.raises(cli_shell.CliError) as err:
        _attach_cmd.attach(_attach_namespace("abc"))
    assert err.value.exit == int(cli_shell.Exit.USAGE)


def test_attach_refuses_the_operators_devorg_session(monkeypatch) -> None:
    """TMUX-E11/R25: a `devorg` without `@devorg` is exit 4, and nothing is moved."""

    def has_tmux() -> bool:
        return True

    monkeypatch.setattr(_attach_cmd, "tmux_available", has_tmux)
    fake = _FakeAttachTmux(devorg_present=True, owned=False)
    monkeypatch.setattr(_attach_cmd.TmuxSessions, "devorg_session_present", fake.devorg_session_present)
    monkeypatch.setattr(_attach_cmd.TmuxSessions, "devorg_owned", fake.devorg_owned)

    with pytest.raises(cli_shell.CliError) as err:
        _attach_cmd.attach(_attach_namespace("13"))
    assert err.value.exit == int(cli_shell.Exit.NOT_ALLOWED)
    assert "did not make it" in err.value.message


def test_attach_switches_into_devorg_and_reconciles(monkeypatch) -> None:
    """TMUX-R21: attach reconciles the frame, then switches the calling client."""

    def has_tmux() -> bool:
        return True

    monkeypatch.setattr(_attach_cmd, "tmux_available", has_tmux)
    monkeypatch.setattr(_attach_cmd, "_in_tmux", lambda: True)
    fake = _FakeAttachTmux()
    # Let the real TmuxSessions reconcile against the private fake by binding
    # the command to a single instance we can observe.
    monkeypatch.setattr(_attach_cmd, "TmuxSessions", lambda: fake)

    code = _attach_cmd.attach(_attach_namespace())
    assert code == 0
    assert fake.reconcile_calls == [[]]  # no issue argument: only the frame
    assert any(c[:2] == ["tmux", "switch-client"] and "=devorg" in c for c in fake.commands)
