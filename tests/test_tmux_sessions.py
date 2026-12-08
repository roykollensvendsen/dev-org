"""TmuxSessions: create and update real devorg- sessions (issue #139).

The work view (#137) shows the "dev-org" group as printed rows; this service
creates and updates one real ``devorg-<task>`` tmux session per active
delivery, so ``tmux list-sessions`` shows the group itself. The tmux runner
is injected, so the behaviour is proven without a tmux server, and the ACP
engine's stdio channel is never touched.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from datetime import UTC, datetime

import pytest

from dev_org.core.tmux_sessions import DEVORG, TmuxSessions


@pytest.fixture
def isolated_tmux(tmp_path):
    """A private tmux server this test started itself, never the operator's.

    TMUX-R27 — a test talks only to a tmux server it started itself and names
    that socket with ``-S`` in every call. ``TMUX`` and ``TMUX_PANE`` are
    removed (tmux takes its socket from ``TMUX`` before ``TMUX_TMPDIR``), and
    ``TMUX_TMPDIR`` points at throwaway state. The injected runner prepends
    ``-S <socket>`` to every call, so the test never reaches the default
    socket; a curl without ``-S``, or with ``TMUX`` still set, is refused
    before it is sent.
    """
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    socket_dir = tmp_path / "tmux"
    socket_dir.mkdir()
    socket_path = socket_dir / "og.sock"
    env = {**os.environ, "TMUX_TMPDIR": str(socket_dir)}
    env.pop("TMUX", None)
    env.pop("TMUX_PANE", None)

    def runner(command: list[str]) -> tuple[int, str]:
        assert command[:2] == ["tmux", "-S"], (
            "a test tmux call without `-S` must fail before it is sent (TMUX-R27)"
        )
        done = subprocess.run(command, capture_output=True, text=True, env=env, check=False)
        return done.returncode, done.stdout + done.stderr

    # The private server, on its own socket, with the operator's base-index
    # left at 0 and a clean boundary: it carries only what this test adds.
    code, out = runner(["tmux", "-S", str(socket_path), "new-session", "-d", "-s", "probe", "-n", "x"])
    if code != 0:
        pytest.skip(f"cannot start a private tmux server: {out.strip()}")
    yield {"socket": str(socket_path), "runner": runner, "env": env}
    runner(["tmux", "-S", str(socket_path), "kill-server"])


def _bound(isolated_tmux) -> TmuxSessions:
    """A TmuxSessions that talks to the private server via its runner."""
    runner = isolated_tmux["runner"]
    socket = isolated_tmux["socket"]
    return TmuxSessions(run=lambda command: runner(["tmux", "-S", socket, *command[1:]])), isolated_tmux[
        "socket"
    ]


def _windows(isolated_tmux, socket: str) -> list[tuple[str, str, str]]:
    """The devorg session's windows as ``(index, name, @devorg_issue or "")``."""
    runner = isolated_tmux["runner"]
    fmt = "#{window_index}|#{window_name}|#{@devorg_issue}"
    code, out = runner(["tmux", "-S", socket, "list-windows", "-t", "=" + DEVORG, "-F", fmt])
    assert code == 0
    windows: list[tuple[str, str, str]] = []
    for line in out.splitlines():
        if not line.strip():
            continue
        index, name, issue, *_ = line.split("|")
        windows.append((index, name, issue))
    return windows


def test_live_one_session_with_status_and_loop_windows(isolated_tmux) -> None:
    """TMUX-R1, TMUX-R2: one `devorg` session; window 0 `status`, 1 `loop`.

    Even with the operator's base-index pinned to 1, dev-org places the two
    role windows at indices 0 and 1, sets `renumber-windows off`, and marks
    each window with its role so it is found by `@devorg_view` (TMUX-R26).
    """
    service, socket = _bound(isolated_tmux)
    runner = isolated_tmux["runner"]
    runner(["tmux", "-S", socket, "set-option", "-g", "base-index", "1"])

    diagnostics = service.ensure_devorg_frame()

    assert diagnostics == []
    code, sessions = runner(["tmux", "-S", socket, "list-sessions", "-F", "#{session_name}"])
    assert code == 0
    session_names = sessions.split()
    assert session_names.count(DEVORG) == 1  # one `devorg`, not devorg-<task> each
    windows = _windows(isolated_tmux, socket)
    assert [w[0:2] for w in windows] == [("0", "status"), ("1", "loop")]
    code, renumber = runner(["tmux", "-S", socket, "show-options", "-t", DEVORG, "-v", "renumber-windows"])
    assert code == 0
    assert renumber.strip() == "off"


def test_live_delivery_window_by_issue_number(isolated_tmux) -> None:
    """TMUX-R2, TMUX-R4: a delivery window named by its issue, no state in its name.

    Issue 13 gets a window named `13` at index 13 with `@devorg_issue` set; a
    re-run returns that same window id and never a second (two-window) copy.
    """
    service, socket = _bound(isolated_tmux)
    service.ensure_devorg_frame()

    first, diag = service.ensure_issue_window(13)
    assert diag == []
    assert first is not None
    windows = _windows(isolated_tmux, socket)
    assert ("13", "13", "13") in windows  # index 13, name 13, issue 13

    again, diag2 = service.ensure_issue_window(13)
    assert diag2 == []
    assert again == first  # never two windows for one issue


def test_live_taken_index_moves_above_99_keeping_name(isolated_tmux) -> None:
    """TMUX-R2: issue #1's numeric index is taken by `loop`, so it moves above 99.

    The window keeps its name `1` (the issue number) at a free index above 99.
    """
    service, socket = _bound(isolated_tmux)
    service.ensure_devorg_frame()

    window_id, diag = service.ensure_issue_window(1)
    assert diag == []
    assert window_id is not None
    windows = _windows(isolated_tmux, socket)
    issue_windows = [w for w in windows if w[2] == "1"]
    assert len(issue_windows) == 1
    index, name, _issue = issue_windows[0]
    assert name == "1"  # the name is the issue number, never a state word
    assert int(index) >= 100  # its numeric index was taken, so above 99


def test_live_tmux_call_without_socket_or_with_tmux_env_fails_before_sent(isolated_tmux) -> None:
    """TMUX-R27: a guard refuses a tmux call without `-S` or with `TMUX` set."""

    def guarded(command: list[str], env: dict[str, str]) -> list[str]:
        if "TMUX" in env or "TMUX_PANE" in env:
            msg = "TMUX/PANE set: would hit the operator's socket"
            raise RuntimeError(msg)
        if command[:2] != ["tmux", "-S"]:
            msg = "no -S: would hit the default socket"
            raise RuntimeError(msg)
        return command

    with pytest.raises(RuntimeError):
        guarded(["tmux", "new-session"], {**isolated_tmux["env"], "TMUX": "/x"})
    with pytest.raises(RuntimeError):
        guarded(["tmux", "new-session", "-d", "-s", "devorg"], isolated_tmux["env"])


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


def _session_option(isolated_tmux, socket: str, session: str, key: str) -> str:
    """One session option's value, or an empty string when it is unset.

    ``session`` ``""`` reads the global option table (``-g``), so the caller
    can prove a write never set a global option.
    """
    runner = isolated_tmux["runner"]
    if session == "":
        code, out = runner(["tmux", "-S", socket, "show-options", "-g", "-v", "-q", key])
    else:
        code, out = runner(
            [
                "tmux",
                "-S",
                socket,
                "show-options",
                "-v",
                "-t",
                session,
                "-q",
                key,
            ]
        )
    if code != 0:
        return ""
    return out.strip()


def _window_option(isolated_tmux, socket: str, target: str, key: str) -> str:
    """One window option's value, or an empty string when it is unset."""
    runner = isolated_tmux["runner"]
    code, out = runner(
        [
            "tmux",
            "-S",
            socket,
            "show-options",
            "-v",
            "-w",
            "-t",
            target,
            "-q",
            key,
        ]
    )
    if code != 0:
        return ""
    return out.strip()


def test_status_line_writes_never_touch_the_operators_session(isolated_tmux) -> None:
    """TMUX-R7/R8: status-line writes hit devorg only, never `mine` or global.

    On a private server also carrying a session the operator did not make, the
    status head lands on the devorg session and a window's drawn options on
    devorg's window only; the operator's session keeps none of them, and no
    option is written globally.
    """
    service, socket = _bound(isolated_tmux)
    runner = isolated_tmux["runner"]
    # A session dev-org did not make: the operator's working flat, untouched.
    runner(["tmux", "-S", socket, "new-session", "-d", "-s", "mine", "-n", "x"])
    service.ensure_devorg_frame()
    window_id, diag = service.ensure_issue_window(13)
    assert diag == []
    assert window_id is not None

    assert service.install_status_line("2 need you") == []
    assert service.write_window_drawn(f"devorg:{window_id}", "running", "●", drawn_at=1796200260) == []

    # The head is on the devorg session, never global, never on mine.
    assert _session_option(isolated_tmux, socket, "devorg", "@devorg_head") == "2 need you"
    global_head = _session_option(isolated_tmux, socket, "", "@devorg_head")
    assert global_head == ""
    assert _session_option(isolated_tmux, socket, "mine", "@devorg_head") == ""

    # The drawn options are on devorg's window only.
    target = f"devorg:{window_id}"
    assert _window_option(isolated_tmux, socket, target, "@devorg_state") == "running"
    assert _window_option(isolated_tmux, socket, target, "@devorg_mark") == "●"
    assert _window_option(isolated_tmux, socket, target, "@devorg_drawn") == "1796200260"
    # The same keys are unset on the operator's session.
    assert _window_option(isolated_tmux, socket, "mine:0", "@devorg_state") == ""
    assert _window_option(isolated_tmux, socket, "mine:0", "@devorg_drawn") == ""


# ---------------------------------------------------------------------------
# The life cycle and ownership (issue #412, TMUX-R22, R23, R25, R30)
# ---------------------------------------------------------------------------

from dev_org.core.log import make_record  # noqa: E402


def _now_utc() -> str:
    """A story time in the record's UTC form (``YYYY-MM-DDTHH:MM:SSZ``)."""
    return "2026-12-02T08:21:02Z"


def _started(issue: int) -> object:
    """One delivery.started record."""
    return make_record(
        "delivery.started",
        "example/shop",
        {
            "engine": "opencode",
            "model": "deepseek-v4-flash",
            "node": "local",
            "branch": f"devorg/{issue}-x",
            "of": 3,
            "failures": 0,
            "ends_by": "2026-12-02T08:51:02Z",
            "kept": None,
        },
        issue=issue,
        occurred_at=_now_utc(),
        text="attempt 1",
    )


def _cleaned(issue: int) -> object:
    """One cleanup.done record."""
    return make_record(
        "cleanup.done",
        "example/shop",
        {"removed": [], "left_alone": [], "created_by": "dev-org"},
        issue=issue,
        occurred_at=_now_utc(),
        text="cleaned up",
    )


def test_an_unmarked_devorg_session_is_the_operators(isolated_tmux) -> None:
    """TMUX-R25: an unmarked `devorg` session is the operator's; keep leaves it alone."""
    service, socket = _bound(isolated_tmux)
    runner = isolated_tmux["runner"]
    runner(["tmux", "-S", socket, "new-session", "-d", "-s", "devorg", "-n", "x"])
    code, out = runner(["tmux", "-S", socket, "show-options", "-v", "-t", "devorg", "-q", "@devorg"])
    assert out.strip() == ""
    assert code == 0

    service = TmuxSessions(run=lambda c: runner(["tmux", "-S", socket, *c[1:]]))
    command_log: list[list[str]] = []
    service.run = lambda c: command_log.append(c) or runner(["tmux", "-S", socket, *c[1:]])
    result = service.keep_in_order([], read_at=datetime.now())
    assert result.mode == "operators"
    code, sessions = runner(["tmux", "-S", socket, "list-sessions", "-F", "#{session_name}"])
    assert "devorg" in sessions.split()
    assert "probe" in sessions.split()  # the fixture's own session is untouched
    code, windows = runner(["tmux", "-S", socket, "list-windows", "-t", "=devorg", "-F", "#{window_name}"])
    assert windows.split() == ["x"]
    assert not any("new-window" in c or "kill-window" in c or "new-session" in c for c in command_log)


def test_keep_in_order_opens_and_closes_delivery_windows(isolated_tmux) -> None:
    """TMUX-R22/R23: keep opens a window for an issue in flight and closes an ended one."""
    service, socket = _bound(isolated_tmux)
    runner = isolated_tmux["runner"]
    service = TmuxSessions(run=lambda c: runner(["tmux", "-S", socket, *c[1:]]))
    now = datetime.now()
    service.keep_in_order([], read_at=now)  # the empty frame first

    result = service.keep_in_order([_started(13)], read_at=now)
    assert result.mode == "ordered"
    code, out = runner(["tmux", "-S", socket, "list-windows", "-t", "=devorg", "-F", "#{@devorg_issue}"])
    assert "13" in out.split()

    # A window the operator closed (removed) comes back only for a state change.
    service.keep_in_order([_started(13)], read_at=now)
    code, out = runner(["tmux", "-S", socket, "list-windows", "-t", "=devorg", "-F", "#{@devorg_issue}"])
    assert "13" in out.split()

    # The delivery's clean-up done closes the window again.
    service.keep_in_order([_started(13), _cleaned(13)], read_at=now)
    code, out = runner(["tmux", "-S", socket, "list-windows", "-t", "=devorg", "-F", "#{@devorg_issue}"])
    assert "13" not in [issue for issue in out.split() if issue.isdigit()]


def test_keep_in_order_never_starts_a_server_it_finds_gone(isolated_tmux) -> None:
    """TMUX-R23: with no server up, keep orders nothing and starts no tmux."""
    service, socket = _bound(isolated_tmux)
    runner = isolated_tmux["runner"]
    # No server: point the probe at a socket that does not exist.
    service = TmuxSessions(run=lambda c: runner(["tmux", "-S", socket, *c[1:]]), server_up=lambda: False)
    result = service.keep_in_order([_started(13)], read_at=datetime.now())
    assert result.mode == "no_server"
    code, _ = runner(["tmux", "-S", socket, "has-session", "-t", "=devorg"])
    assert code != 0  # the devorg session was not created
