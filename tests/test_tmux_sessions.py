"""TmuxSessions: create and update real devorg- sessions (issue #139).

The work view (#137) shows the "dev-org" group as printed rows; this service
creates and updates one real ``devorg-<task>`` tmux session per active
delivery, so ``tmux list-sessions`` shows the group itself. The tmux runner
is injected, so the behaviour is proven without a tmux server, and the ACP
engine's stdio channel is never touched.
"""

from __future__ import annotations

from dev_org.core.tmux_sessions import TmuxSessions


class FakeTmux:
    """A tmux double: records commands and simulates sessions and panes.

    ``panes`` maps a window target to its panes' start commands in index
    order, so the reconciler can see what the first pane runs; ``dead_panes``
    marks pane targets reported dead (``pane_dead`` == 1, the `pane_dead`
    prefix of the display-message answer); ``fail_commands`` are tmux
    subcommands that answer non-zero.
    """

    def __init__(self) -> None:
        """Start with no sessions, no panes, and no failures."""
        self.sessions: set[str] = set()
        self.commands: list[list[str]] = []
        self.panes: dict[str, list[str]] = {}
        self.dead_panes: set[str] = set()
        self.fail_commands: set[str] = set()

    def run(self, command: list[str]) -> tuple[int, str]:
        """Answer like tmux: has-session 0/1, panes by target, others 0."""
        self.commands.append(command)
        kind = command[:2]
        if kind == ["tmux", "has-session"]:
            return (0, "") if command[3] in self.sessions else (1, "no session")
        if kind == ["tmux", "list-sessions"]:
            return (0, "\n".join(sorted(self.sessions)) + ("\n" if self.sessions else ""))
        if kind == ["tmux", "kill-session"]:
            self.sessions.discard(command[3])
            self.panes.pop(command[3] + ":0", None)
        if kind == ["tmux", "new-session"]:
            return self._new_session(command)
        if kind == ["tmux", "split-window"]:
            if "split-window" in self.fail_commands:
                return (1, "split refused")
            self.panes.setdefault(command[3], []).append(command[5])
        if kind == ["tmux", "display-message"]:
            return self._display_message(command)
        if kind == ["tmux", "respawn-pane"]:
            window, index = command[3].rsplit(".", 1)
            panes = self.panes.setdefault(window, [])
            while len(panes) <= int(index):
                panes.append("")
            panes[int(index)] = command[5]
        return (0, "")

    def _new_session(self, command: list[str]) -> tuple[int, str]:
        """Create a session in the double, honouring a configured failure."""
        if "new-session" in self.fail_commands:
            return (1, "create refused")
        name = command[4]
        self.sessions.add(name)
        start = command[7] if len(command) > 7 else ""
        self.panes[f"{name}:0"] = [start]
        return (0, "")

    def _display_message(self, command: list[str]) -> tuple[int, str]:
        """The pane state answer for one target, or 1 when the pane is gone."""
        target = command[3]
        window, index = target.rsplit(".", 1)
        if self.panes.get(window) is None or int(index) >= len(self.panes[window]):
            return (1, "no pane")
        return (0, _pane_state(self.panes[window][int(index)], dead=target in self.dead_panes))


def _pane_state(start_command: str, *, dead: bool) -> str:
    """The ``#{pane_dead}#{pane_start_command}`` a real tmux would answer."""
    return ("1" if dead else "0") + start_command


def _row(task_id: str, *, status: str = "running") -> dict[str, object]:
    """A work-view row as the service sees it."""
    return {"task_id": task_id, "status": status, "last_verified_progress": "touched a.py", "title": "T"}


def test_a_new_delivery_creates_a_devorg_session() -> None:
    """An active row with no session yet creates one, named devorg-<task>."""
    tmux = FakeTmux()
    service = TmuxSessions(run=tmux.run)

    names, _ = service.apply([_row("t-GH-95")])

    assert names == ["devorg-t-GH-95"]
    assert "devorg-t-GH-95" in tmux.sessions
    created = [c for c in tmux.commands if c[0:2] == ["tmux", "new-session"]]
    assert len(created) == 1
    assert created[0][2] == "-d"  # detached
    assert created[0][4] == "devorg-t-GH-95"  # the session name


def test_an_existing_session_is_updated_not_recreated() -> None:
    """A session already running is renamed, never created twice."""
    tmux = FakeTmux()
    service = TmuxSessions(run=tmux.run)
    service.apply([_row("t-GH-95")])  # creates it
    tmux.commands.clear()

    names, _ = service.apply([_row("t-GH-95", status="waiting")])

    assert names == ["devorg-t-GH-95"]
    assert len(tmux.sessions) == 1  # still one session
    renamed = [c for c in tmux.commands if c[0:2] == ["tmux", "rename-window"]]
    assert len(renamed) == 1  # updated, not recreated
    assert renamed[0][3] == "devorg-t-GH-95:0"  # the single window


def test_multiple_deliveries_become_a_group() -> None:
    """Two active rows become two sessions, forming the devorg- group."""
    tmux = FakeTmux()
    service = TmuxSessions(run=tmux.run)

    names, _ = service.apply([_row("t-GH-95"), _row("t-GH-96")])

    assert names == ["devorg-t-GH-95", "devorg-t-GH-96"]
    assert tmux.sessions == {"devorg-t-GH-95", "devorg-t-GH-96"}


def test_the_window_title_carries_status_and_progress() -> None:
    """The session's window is titled with the delivery's status and progress."""
    tmux = FakeTmux()
    service = TmuxSessions(run=tmux.run)

    service.apply([_row("t-GH-95")])

    created = [c for c in tmux.commands if c[0:2] == ["tmux", "new-session"]]
    title = created[0][6]  # new-session -d -s <name> -n <title>
    assert "devorg-t-GH-95" in title
    assert "[running]" in title
    assert "touched a.py" in title


def test_a_new_session_pane_runs_the_live_view_command() -> None:
    """With a view command set, the new session's pane shows the work.

    Selecting the session must show the delivery's live view, not an empty
    shell — the engine keeps its stdio, so the pane runs the follow loop.
    """
    tmux = FakeTmux()
    view = "while true; do clear; dev-org follow 2>/dev/null; sleep 5; done"
    service = TmuxSessions(run=tmux.run, view_command=view)

    service.apply([_row("t-GH-95")])

    created = [c for c in tmux.commands if c[0:2] == ["tmux", "new-session"]]
    assert len(created) == 1
    assert created[0][7] == view  # the pane command comes after the title


def test_without_a_view_command_the_pane_is_left_to_the_shell() -> None:
    """No view command means a plain session; the service does not force one."""
    tmux = FakeTmux()
    service = TmuxSessions(run=tmux.run)

    service.apply([_row("t-GH-95")])

    created = [c for c in tmux.commands if c[0:2] == ["tmux", "new-session"]]
    assert len(created[0]) == 7  # no command after the title


def test_a_history_command_adds_a_drill_in_pane_per_task() -> None:
    """With a history command set, each new session gets a second pane.

    The second pane runs the engine's session history for that task (issue
    #155): the template's ``{task_id}`` is rendered per row, so selecting
    the session and switching panes drills into the engine's own transcript
    while the engine keeps its stdio.
    """
    tmux = FakeTmux()
    history = "while true; do clear; dev-org session --task {task_id} 2>/dev/null; sleep 5; done"
    service = TmuxSessions(run=tmux.run, view_command="dev-org follow", history_command=history)

    service.apply([_row("t-GH-95")])

    splits = [c for c in tmux.commands if c[0:2] == ["tmux", "split-window"]]
    assert len(splits) == 1
    assert splits[0][3] == "devorg-t-GH-95:0"  # inside this session's window
    assert "dev-org session --task t-GH-95" in splits[0][5]


def test_history_is_not_duplicated_on_update() -> None:
    """An existing session is retitled, never given a second history pane."""
    tmux = FakeTmux()
    history = "dev-org session --task {task_id}"
    service = TmuxSessions(run=tmux.run, view_command="dev-org follow", history_command=history)
    service.apply([_row("t-GH-95")])  # creates session + history pane
    tmux.commands.clear()

    service.apply([_row("t-GH-95", status="waiting")])  # update only

    splits = [c for c in tmux.commands if c[0:2] == ["tmux", "split-window"]]
    assert splits == []  # no second history pane on an existing session


def test_a_removed_pane_is_repaired_on_reconciliation() -> None:
    """A view pane that died is respawned, so a removed pane is brought back.

    The first reconciliation creates the session; then the view pane is
    removed (an operator closes it, or the command dies). The next
    reconciliation must repair it instead of leaving a blank pane.
    """
    tmux = FakeTmux()
    view = "while true; do clear; dev-org follow; sleep 5; done"
    service = TmuxSessions(run=tmux.run, view_command=view)
    service.apply([_row("t-GH-95")])
    tmux.commands.clear()
    tmux.dead_panes.add("devorg-t-GH-95:0.0")  # the view pane is now dead

    names, diagnostics = service.apply([_row("t-GH-95")])

    assert names == ["devorg-t-GH-95"]
    respawns = [c for c in tmux.commands if c[0:2] == ["tmux", "respawn-pane"]]
    assert len(respawns) == 1
    assert respawns[0][3] == "devorg-t-GH-95:0.0"  # the repaired view pane
    assert respawns[0][5] == view  # it runs the live view again
    assert any("repaired" in d for d in diagnostics)


def test_a_removed_view_pane_is_recreated_on_reconciliation() -> None:
    """Removing the view pane (so the history pane becomes the first) is repaired.

    An operator closing the view pane leaves the session's first pane running
    something else. Reconciliation must put the live view back onto the first
    pane, not mistake the surviving pane for it.
    """
    tmux = FakeTmux()
    view = "while true; do clear; dev-org follow; sleep 5; done"
    history = "dev-org session --task {task_id}"
    service = TmuxSessions(run=tmux.run, view_command=view, history_command=history)
    service.apply([_row("t-GH-95")])
    tmux.commands.clear()
    # The view pane was removed; the history pane now sits in the first slot.
    tmux.panes["devorg-t-GH-95:0"] = ["dev-org session --task t-GH-95"]

    names, diagnostics = service.apply([_row("t-GH-95")])

    assert names == ["devorg-t-GH-95"]
    respawns = [c for c in tmux.commands if c[0:2] == ["tmux", "respawn-pane"]]
    assert len(respawns) == 1
    assert respawns[0][3] == "devorg-t-GH-95:0.0"  # the first (view) slot
    assert respawns[0][5] == view  # the live view is back
    assert any("repaired" in d for d in diagnostics)


def test_a_creation_failure_is_surfaced_never_raised() -> None:
    """A session tmux cannot create is reported, and the delivery continues.

    ``apply`` must never raise because tmux refused a command: the failure is
    a visible diagnostic for the operator, not an interruption of the work.
    """
    tmux = FakeTmux()
    tmux.fail_commands.add("new-session")
    service = TmuxSessions(run=tmux.run, view_command="dev-org follow")

    names, diagnostics = service.apply([_row("t-GH-95")])

    assert names == ["devorg-t-GH-95"]
    assert any("cannot create session" in d for d in diagnostics)


def test_a_split_failure_is_surfaced_never_raised() -> None:
    """A history pane tmux cannot split is reported; the session still exists."""
    tmux = FakeTmux()
    tmux.fail_commands.add("split-window")
    service = TmuxSessions(run=tmux.run, view_command="dev-org follow", history_command="dev-org session")

    names, diagnostics = service.apply([_row("t-GH-95")])

    assert names == ["devorg-t-GH-95"]
    assert "devorg-t-GH-95" in tmux.sessions  # the view session exists anyway
    assert any("cannot create history pane" in d for d in diagnostics)


def test_a_finished_deliverys_session_is_removed_on_reconcile() -> None:
    """A session whose delivery is no longer active is killed, not shown in flight.

    The leak (issue #216): a finished delivery left its devorg- session behind,
    so the next reconcile showed it as "in flight" and the documented-command
    tests failed until the operator killed stale sessions by hand. remove_stale
    lists devorg- sessions and kills every one that is not an active row.
    """
    tmux = FakeTmux()
    service = TmuxSessions(run=tmux.run, view_command="dev-org follow")
    service.apply([_row("t-GH-95")])
    assert "devorg-t-GH-95" in tmux.sessions  # created while active

    # The delivery ended: reconcile against an empty active set.
    removed = service.remove_stale([])

    assert removed == ["devorg-t-GH-95"]
    assert "devorg-t-GH-95" not in tmux.sessions  # the ended session is gone
    assert any(cmd[:2] == ["tmux", "kill-session"] for cmd in tmux.commands)


def test_remove_stale_keeps_active_sessions_and_kills_only_ended_ones() -> None:
    """One live and one ended delivery: only the ended session is removed."""
    tmux = FakeTmux()
    service = TmuxSessions(run=tmux.run, view_command="dev-org follow")
    service.apply([_row("t-GH-95"), _row("t-GH-96")])
    assert {"devorg-t-GH-95", "devorg-t-GH-96"} <= tmux.sessions

    # t-GH-96 is still active; t-GH-95 ended.
    removed = service.remove_stale(["devorg-t-GH-96"])

    assert removed == ["devorg-t-GH-95"]
    assert "devorg-t-GH-96" in tmux.sessions  # still active, kept
    assert "devorg-t-GH-95" not in tmux.sessions  # ended, removed
    killed = [c[3] for c in tmux.commands if c[:2] == ["tmux", "kill-session"]]
    assert killed == ["devorg-t-GH-95"]


def test_a_new_session_pane_is_seeded_with_the_deliverys_context() -> None:
    """The pane's command names issue, attempt, engine, model, action, result.

    The view command is rendered per row, so even on a cold start the pane
    shows why the delivery exists before the live follow loop takes over.
    """
    tmux = FakeTmux()
    rendered: dict[str, object] = {}

    def view(row: dict[str, object]) -> str:
        rendered.update(row)
        return "dev-org follow"

    service = TmuxSessions(run=tmux.run, view_command=view)
    service.apply([_row("t-GH-95", status="running")])

    created = [c for c in tmux.commands if c[0:2] == ["tmux", "new-session"]]
    assert len(created) == 1
    assert created[0][7] == "dev-org follow"  # the rendered per-row command
    assert rendered["task_id"] == "t-GH-95"  # the row reached the renderer


def test_detach_and_reattach_reconcile_the_same_session() -> None:
    """Reconciliation never duplicates an attached session: one session, one pane.

    A session is created detached and later reattached by the operator; a
    further reconciliation (while the delivery continues) must retitle the
    same session, not create a second one or respawn its live pane.
    """
    tmux = FakeTmux()
    service = TmuxSessions(run=tmux.run, view_command="dev-org follow", history_command="dev-org session")
    service.apply([_row("t-GH-95")])  # first delivery view
    tmux.commands.clear()

    names, diagnostics = service.apply([_row("t-GH-95", status="running")])  # reattach view

    assert names == ["devorg-t-GH-95"]
    assert len(tmux.sessions) == 1  # still the one session
    created = [c for c in tmux.commands if c[0:2] == ["tmux", "new-session"]]
    assert created == []  # never recreated
    respawns = [c for c in tmux.commands if c[0:2] == ["tmux", "respawn-pane"]]
    assert respawns == []  # the live pane is untouched
    assert diagnostics == []
