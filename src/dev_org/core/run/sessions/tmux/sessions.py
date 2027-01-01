"""Real devorg- tmux sessions over the work view (issue #139).

The work view (#137) shows a "dev-org" group with colours, but only as
printed rows. An operator who runs ``tmux list-sessions`` still sees no
``devorg-*`` sessions, because dev-org's deliveries run as background ACP
processes with no tty. This service creates and updates one real
``devorg-<task>`` tmux session per active delivery, so the group is visible
in tmux itself — and attachable, like the math-quest sessions.

Design constraint: the ACP engine must keep stdio to the SDK, so it cannot
run inside a tmux pane. Each ``devorg-`` session is therefore a *view* of
the delivery (status, last progress, title), not the engine's own process.
The service talks to tmux through an injected runner, so it is testable
without a tmux server and never touches the ACP channel.
"""

from __future__ import annotations

import subprocess
import time
from typing import TYPE_CHECKING

from dev_org.core.observe.views.views import windows
from dev_org.core.run.sessions.tmux.lead_window import LeadWindow
from dev_org.core.run.sessions.tmux.names import session_option_target, session_target, window_target

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from datetime import datetime

    from dev_org.core.observe.log.log import LogRecord
    from dev_org.core.run.sessions.tmux.names import TmuxResult


class TmuxSessions(LeadWindow):
    """Create, update, and repair ``devorg-`` tmux sessions from work-view rows.

    ``run`` executes tmux commands and returns ``(returncode, output)``; it
    is injected so tests can fake it. Each active row becomes one session
    named ``devorg-<task>`` whose single window is titled with the
    delivery's status and last progress.

    A new session's pane runs ``view_command`` (a live view of the delivery,
    e.g. a ``dev-org follow`` loop) instead of an empty shell, so selecting
    the session shows the work — the engine itself stays on its stdio
    channel (ACP), so the pane is a view, never the engine's tty. The
    service *reconciles*: it creates a missing session, retitles a live one,
    and brings back a view pane that died, so an operator who removes a pane
    gets it back on the next reconciliation. A tmux failure is returned as a
    diagnostic, never raised, so the delivery keeps running (issue #183).
    """

    def __init__(
        self,
        *,
        run: Callable[[list[str]], TmuxResult] | None = None,
        view_command: str | Callable[[dict[str, object]], str] | None = None,
        history_command: str | Callable[[dict[str, object]], str] | None = None,
        window_commands: Mapping[str, str] | None = None,
        server: str | None = None,
    ) -> None:
        """Bind the service to a tmux runner and the pane's live view command.

        ``view_command`` is the first pane's live view of the delivery (the
        work view). It is either a fixed command string or a callable that
        renders a per-row command from one work-view row, so a delivery's own
        context (issue, attempt, engine, model) can be seeded even when the
        trace is empty. ``history_command`` is an optional second pane showing
        the engine's own session history for the task (issue #155); it is a
        template containing ``{task_id}`` (or a callable), rendered per row so
        the operator switches panes to the transcript while the engine keeps
        its stdio. ``window_commands`` maps a role window's name to the pane
        command it runs — ``status`` (the overview) and ``loop`` (``dev-org
        log --follow``) in the one ``devorg`` session (TMUX-R13); a role with
        no entry runs a plain shell. The caller (the CLI/service) picks these,
        so the adapter never names a concrete command itself.

        ``server`` names the dedicated tmux server the dev-org views live on
        (t-GH-688). It is passed as ``tmux -L <server>`` on every command, so
        the operator's own server is structurally unreachable: a removal here
        can never be the last session on the operator's server, and an
        operator-chosen session name (like the lost ``devorg-work`` and
        ``claude-code-work`` sessions of 2026-12-11) can never be matched or
        killed. When None the commands run on the default server (legacy
        embedding/tests).
        """
        self.view_command = view_command
        self.history_command = history_command
        self.window_commands = dict(window_commands) if window_commands else {}
        self._server = server
        self.run = run or self._run
        if server:
            inner = self.run
            base = ["tmux", "-L", server]

            def run_on_server(command: list[str]) -> TmuxResult:
                """Run one tmux command on the dedicated dev-org server."""
                if command[:1] == ["tmux"]:
                    command = base + command[1:]
                return inner(command)

            self.run = run_on_server

    def apply(self, rows: list[dict[str, object]]) -> tuple[list[str], list[str]]:
        """Reconcile one session per active row; return ``(names, diagnostics)``.

        For every row the session is created when absent (its first pane runs
        the live view, plus a history pane when set), retitled when present,
        and its view pane is repaired when it died. A change that could not be
        made is reported in ``diagnostics`` — visibly, without interrupting the
        delivery. The names are returned so the caller can drop sessions whose
        deliveries ended.
        """
        names: list[str] = []
        diagnostics: list[str] = []
        for row in rows:
            name = f"devorg-{row['task_id']}"
            status = str(row["status"])
            progress = str(row.get("last_verified_progress") or "no verified progress yet")
            title = f"{name} [{status}] {progress}"
            view_cmd = self._render_view(row)
            if self._exists(name):
                diagnostics.extend(self._retitle(name, title))
                alive, repaired, note = self._ensure_view_pane(name, view_cmd)
                if repaired or not alive:
                    diagnostics.append(f"{name}: {note}")
            else:
                command = ["tmux", "new-session", "-d", "-s", name, "-n", title]
                if view_cmd is not None:
                    command.append(view_cmd)
                code, out = self.run(command)
                if code != 0:
                    diagnostics.append(f"{name}: cannot create session: {out.strip()}")
                    names.append(name)
                    continue
                # Mark the session dev-org-owned at creation (t-GH-688): removal
                # ever happens only by this marker, never by name prefix, so an
                # operator session that happens to start with ``devorg-`` can
                # never be matched or killed. Best-effort: a failed mark keeps
                # the session (it simply will not be auto-removed).
                self.run(["tmux", "set-option", "-t", session_option_target(name), "@devorg_owned", "1"])
                if self.history_command:
                    rendered = self._render_history(row)
                    split = ["tmux", "split-window", "-t", f"{session_target(name)}:0", "-h", rendered]
                    code, out = self.run(split)
                    if code != 0:
                        diagnostics.append(f"{name}: cannot create history pane: {out.strip()}")
            names.append(name)
        return names, diagnostics

    def remove_stale(self, active_names: list[str]) -> tuple[list[str], list[str]]:
        """Kill dev-org-owned sessions no longer active; return ``(removed, diagnostics)``.

        A finished delivery leaves its tmux session behind, so the next
        reconcile would show it as "in flight" even though its delivery has
        ended (issue #216). This lists the existing sessions and removes every
        one that carries the dev-org ownership marker (``@devorg_owned``, set
        at creation) and is not among ``active_names`` — never by name prefix
        (t-GH-688: on 2026-12-11 a prefix match killed an operator's
        ``devorg-work`` session, and the server exit took every other session
        with it). On the dedicated server this is also structurally safe: the
        operator's server is a different socket. A session tmux refuses to
        remove is not among the removed ones; a diagnostic names it and tmux's
        own words, and the pass goes on (TMUX-R30). After a removal the server is re-checked, so a
        removal that took the whole (dev-org) server down is visible.
        """
        active = set(active_names)
        removed: list[str] = []
        diagnostics: list[str] = []
        code, out = self.run(["tmux", "list-sessions", "-F", "#{session_name} #{@devorg_owned}"])
        if code != 0:
            return removed, diagnostics  # cannot list; leave sessions alone
        for line in out.splitlines():
            name, _, owned = line.partition(" ")
            if owned == "1" and name not in active:
                code, out = self.run(["tmux", "kill-session", "-t", session_target(name)])
                if code == 0:
                    removed.append(name)
                else:
                    diagnostics.append(f"{name}: cannot remove session: {out.strip()}")
        if removed:
            # The server must survive a removal pass (AC t-GH-688): if the
            # last dev-org session was the last on this server, the server
            # exited — a later reconcile would recreate it, but the pass
            # records it instead of pretending nothing happened.
            code, _ = self.run(["tmux", "list-sessions", "-F", "#{session_name}"])
            if code != 0:
                removed.append("__server_exited__")
        return removed, diagnostics

    def remove_ended(self, name: str) -> str | None:
        """Remove one ended delivery's own session; return why it stayed, or ``None``.

        Only a session carrying the ownership marker is removed (t-GH-688). A
        missing session or server leaves nothing to remove (t-GH-1302).
        """
        code, out = self.run(
            ["tmux", "display-message", "-p", "-t", session_option_target(name), "#{@devorg_owned}"]
        )
        if code != 0 or out.strip() != "1":
            return None
        code, out = self.run(["tmux", "kill-session", "-t", session_target(name)])
        if code != 0 and self._exists(name):
            return out.strip() or "tmux kill-session failed"
        return None

    def write_window_drawn(
        self,
        window_id: str,
        state: str,
        mark: str,
        *,
        drawn_at: int | None = None,
    ) -> list[str]:
        """Record one window's state, mark, and its drawing time (TMUX-R7, R8).

        The window is named by its id (``@N``) inside the exact ``devorg``
        session (TMUX-R26).

        A view writes these on its own window as it draws, so mark and screen
        never disagree (TMUX-R7). ``@devorg_drawn`` is the real time in whole
        seconds since 1970 — never the fixture's time — so the status line can
        tell a stale view from the tmux clock (TMUX-R8). State and mark are
        cleaned for a tmux option (control characters and an escape drawn as
        ``?``); a mark is one of the vocabulary's own marks, which never holds
        a ``#``. ``drawn_at`` is the time to
        write, taken from the real clock when absent; a test passes its own to
        fix the moment, but the default is always real. Only the window is
        touched (``-w``, no global option), and the session it belongs to is
        never the operator's. A failure is a diagnostic, never raised.
        """
        moment = drawn_at if drawn_at is not None else int(time.time())
        diagnostics: list[str] = []
        values = {
            "@devorg_state": windows.clean_text(state),
            "@devorg_mark": windows.clean_text(mark),
            "@devorg_drawn": str(moment),
        }
        for key, value in values.items():
            code, out = self.run(["tmux", "set-option", "-w", "-t", window_target(window_id), key, value])
            if code != 0:
                diagnostics.append(f"{window_id}: cannot set {key}: {out.strip()}")
        return diagnostics

    def apply_delivery_needs(
        self,
        window_id: str,
        records: Sequence[LogRecord],
        issue: int,
        *,
        read_at: datetime,
        read_failed: bool = False,
    ) -> list[str]:
        """Write one delivery window's need options from the log; return diagnostics.

        A window that waits on the operator carries ``@devorg_need`` set to
        its kind and ``@waiting`` set to ``box`` (TMUX-R6); the drawing that
        follows the answer finds no need and unsets both, within one redraw
        of the caller. The count of what needs the operator is never set
        here: it is line 1 of ``dev-org status``, not a count of windows.
        A view that cannot read the log leaves the options as they were
        (TMUX-E16). A refusal before any engine runs opens no window, so a
        delivery with no ``delivery.started`` gets no options either
        (TMUX-R19). A tmux failure is a diagnostic, never raised.
        """
        if read_failed:
            return []
        options = (
            windows.window_options(records, issue, read_at=read_at)
            if windows.opens_window(records, issue)
            else {}
        )
        diagnostics: list[str] = []
        for key in ("@devorg_need", "@waiting"):
            if key in options:
                code, out = self.run(
                    ["tmux", "set-option", "-w", "-t", window_target(window_id), key, options[key]]
                )
                if code != 0:
                    diagnostics.append(f"{window_id}: cannot set {key}: {out.strip()}")
            else:
                # tmux has no unset-option command; -u unsets, and -w keeps it
                # on this window only, never on the whole session.
                code, out = self.run(["tmux", "set-option", "-w", "-u", "-t", window_target(window_id), key])
                if code != 0:
                    diagnostics.append(f"{window_id}: cannot unset {key}: {out.strip()}")
        return diagnostics

    def _retitle(self, name: str, title: str) -> list[str]:
        """Give a session's window its current title; return why tmux refused, if it did."""
        code, out = self.run(["tmux", "rename-window", "-t", f"{session_target(name)}:0", title])
        return [] if code == 0 else [f"{name}: cannot rename window: {out.strip()}"]

    def _render_view(self, row: dict[str, object]) -> str | None:
        """The view command for one row: fixed command or rendered per row."""
        view = self.view_command
        if isinstance(view, str):
            return view
        if view is not None:
            return view(row)
        return None

    def _render_history(self, row: dict[str, object]) -> str:
        """The history command for one row from its ``{task_id}`` or callable."""
        history = self.history_command
        if history is None:
            return ""
        if isinstance(history, str):
            return history.replace("{task_id}", str(row["task_id"]))
        return history(row)

    def _ensure_view_pane(self, name: str, view_cmd: str | None) -> tuple[bool, bool, str]:
        """Whether the first pane still shows the view; repair it if it is gone.

        A pane that was removed or failed no longer runs the live view. The
        first pane's dead flag and start command are read together: if it is
        dead, or it should be running the live view but is running something
        else instead, the view command is respawned into it so a removed pane
        is brought back (issue #183). Returns ``(alive, repaired, note)``.
        """
        code, out = self.run(
            [
                "tmux",
                "display-message",
                "-t",
                f"{session_target(name)}:0.0",
                "-p",
                "#{pane_dead}#{pane_start_command}",
            ]
        )
        if code == 0:
            dead = out.startswith("1")
            start = out[1:]
            view_expected = view_cmd is not None and "dev-org follow" in view_cmd
            missing = dead or (view_expected and "dev-org follow" not in start)
        else:
            missing = True
        if not missing:
            return True, False, ""
        if view_cmd is None:
            return False, False, f"{name}: view pane is gone but there is no view command"
        code, out = self.run(["tmux", "respawn-pane", "-t", f"{session_target(name)}:0.0", "-k", view_cmd])
        if code == 0:
            return True, True, f"{name}: repaired the view pane"
        return False, False, f"{name}: pane respawn failed: {out.strip()}"

    def _exists(self, name: str) -> bool:
        """Whether a tmux session with this name is running."""
        code, _ = self.run(["tmux", "has-session", "-t", session_target(name)])
        return code == 0

    @staticmethod
    def _run(command: list[str]) -> TmuxResult:
        """Run one tmux command; an error is reported, never silent."""
        done = subprocess.run(  # noqa: S603 - tmux with our own arguments
            command, capture_output=True, text=True, check=False
        )
        return (done.returncode, done.stdout + done.stderr)


__all__ = ["TmuxSessions"]
