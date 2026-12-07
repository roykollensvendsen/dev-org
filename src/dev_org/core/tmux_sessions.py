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
from typing import TYPE_CHECKING

from dev_org.core import tmux_views

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import datetime

    from dev_org.core.log import LogRecord

#: How a tmux command answers: (exit code, combined output).
TmuxResult = tuple[int, str]


class TmuxSessions:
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
        its stdio.
        """
        self.run = run or self._run
        self.view_command = view_command
        self.history_command = history_command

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
                self.run(["tmux", "rename-window", "-t", f"{name}:0", title])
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
                if self.history_command:
                    rendered = self._render_history(row)
                    code, out = self.run(["tmux", "split-window", "-t", f"{name}:0", "-h", rendered])
                    if code != 0:
                        diagnostics.append(f"{name}: cannot create history pane: {out.strip()}")
            names.append(name)
        return names, diagnostics

    def remove_stale(self, active_names: list[str]) -> list[str]:
        """Kill devorg- sessions that are no longer active; return removed names.

        A finished delivery leaves its tmux session behind, so the next
        reconcile would show it as "in flight" even though its delivery has
        ended (issue #216). This lists the existing ``devorg-*`` sessions and
        removes every one that is not among ``active_names``. Best-effort and
        silent on failure, matching the reconciler's contract: a tmux problem
        never fails the delivery.
        """
        active = set(active_names)
        removed: list[str] = []
        code, out = self.run(["tmux", "list-sessions", "-F", "#{session_name}"])
        if code != 0:
            return removed  # cannot list; leave sessions alone
        for line in out.splitlines():
            name = line.strip()
            if name.startswith("devorg-") and name not in active:
                self.run(["tmux", "kill-session", "-t", name])
                removed.append(name)
        return removed

    def apply_delivery_needs(
        self,
        target: str,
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
            tmux_views.window_options(records, issue, read_at=read_at)
            if tmux_views.opens_window(records, issue)
            else {}
        )
        diagnostics: list[str] = []
        for key in ("@devorg_need", "@waiting"):
            if key in options:
                code, out = self.run(["tmux", "set-option", "-w", "-t", target, key, options[key]])
                if code != 0:
                    diagnostics.append(f"{target}: cannot set {key}: {out.strip()}")
            else:
                # tmux has no unset-option command; -u unsets, and -w keeps it
                # on this window only, never on the whole session.
                code, out = self.run(["tmux", "set-option", "-w", "-u", "-t", target, key])
                if code != 0:
                    diagnostics.append(f"{target}: cannot unset {key}: {out.strip()}")
        return diagnostics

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
        target = f"{name}:0.0"
        code, out = self.run(
            ["tmux", "display-message", "-t", target, "-p", "#{pane_dead}#{pane_start_command}"]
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
        code, out = self.run(["tmux", "respawn-pane", "-t", target, "-k", view_cmd])
        if code == 0:
            return True, True, f"{name}: repaired the view pane"
        return False, False, f"{name}: pane respawn failed: {out.strip()}"

    def _exists(self, name: str) -> bool:
        """Whether a tmux session with this name is running."""
        code, _ = self.run(["tmux", "has-session", "-t", name])
        return code == 0

    @staticmethod
    def _run(command: list[str]) -> TmuxResult:
        """Run one tmux command; an error is reported, never silent."""
        done = subprocess.run(  # noqa: S603 - tmux with our own arguments
            command, capture_output=True, text=True, check=False
        )
        return (done.returncode, done.stdout + done.stderr)


__all__ = ["TmuxResult", "TmuxSessions"]
