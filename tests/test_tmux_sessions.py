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
    """A tmux double: records every command and simulates has-session."""

    def __init__(self) -> None:
        """Start with no sessions."""
        self.sessions: set[str] = set()
        self.commands: list[list[str]] = []

    def run(self, command: list[str]) -> tuple[int, str]:
        """Answer like tmux: has-session 0/1, others 0."""
        self.commands.append(command)
        if command[0:2] == ["tmux", "has-session"]:
            name = command[3]
            return (0, "") if name in self.sessions else (1, "no session")
        if command[0:2] == ["tmux", "new-session"]:
            name = command[4]
            self.sessions.add(name)
        return (0, "")


def _row(task_id: str, *, status: str = "running") -> dict[str, object]:
    """A work-view row as the service sees it."""
    return {"task_id": task_id, "status": status, "last_verified_progress": "touched a.py", "title": "T"}


def test_a_new_delivery_creates_a_devorg_session() -> None:
    """An active row with no session yet creates one, named devorg-<task>."""
    tmux = FakeTmux()
    service = TmuxSessions(run=tmux.run)

    names = service.apply([_row("t-GH-95")])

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

    names = service.apply([_row("t-GH-95", status="waiting")])

    assert names == ["devorg-t-GH-95"]
    assert len(tmux.sessions) == 1  # still one session
    renamed = [c for c in tmux.commands if c[0:2] == ["tmux", "rename-window"]]
    assert len(renamed) == 1  # updated, not recreated
    assert renamed[0][3] == "devorg-t-GH-95:0"  # the single window


def test_multiple_deliveries_become_a_group() -> None:
    """Two active rows become two sessions, forming the devorg- group."""
    tmux = FakeTmux()
    service = TmuxSessions(run=tmux.run)

    names = service.apply([_row("t-GH-95"), _row("t-GH-96")])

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
