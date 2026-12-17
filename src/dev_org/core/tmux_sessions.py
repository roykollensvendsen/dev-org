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

import re
import shutil
import subprocess
import time
from typing import TYPE_CHECKING

from dev_org.core import tmux_views

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from datetime import datetime

    from dev_org.core.log import LogRecord

#: How a tmux command answers: (exit code, combined output).
TmuxResult = tuple[int, str]

#: The name of the one session the spec's tmux surface lives in (TMUX-R1).
DEVORG = "devorg"

#: The value `@devorg` carries on a session and a window dev-org made: the
#: version of the options table (TMUX-R25, spec "For programs"). A session
#: named `devorg` without it is the operator's and dev-org leaves it alone.
OWNED_MARK = "1"

#: The oldest tmux that carries the options and window-id targets dev-org needs
#: (TMUX-R28): an older one is treated as missing.
_MIN_TMUX_MAJOR = 3
_MIN_TMUX_MINOR = 2

_VERSION_RE = re.compile(r"tmux\s+(\d+)\.(\d+)")


def tmux_available() -> bool:
    """Whether a tmux binary is on the path and new enough (TMUX-R28)."""
    binary = shutil.which("tmux")
    if binary is None:
        return False
    version = tmux_version(binary)
    return version is not None and version >= (_MIN_TMUX_MAJOR, _MIN_TMUX_MINOR)


def tmux_version(binary: str | None = None) -> tuple[int, int] | None:
    """The installed tmux version as ``(major, minor)``, or None when it is old/absent.

    ``tmux -V`` prints ``tmux 3.2`` (or a ``3.2a`` suffix, which counts as
    3.2). A binary that does not answer a parseable version is treated as
    absent, so no version ever means "old" without evidence.
    """
    path = binary or shutil.which("tmux")
    if path is None:
        return None
    try:
        done = subprocess.run(  # noqa: S603 - a probe with our own argument
            [path, "-V"], capture_output=True, text=True, timeout=5, check=False
        )
        stdout = done.stdout or ""
        match = _VERSION_RE.search(stdout)
        if match is None:
            return None
        return (int(match.group(1)), int(match.group(2)))
    except OSError:
        return None


def tmux_meets_requirements(version: tuple[int, int] | None) -> bool:
    """Whether ``version`` is 3.2 or newer (TMUX-R28)."""
    return version is not None and version >= (_MIN_TMUX_MAJOR, _MIN_TMUX_MINOR)


#: The dedicated tmux server dev-org's views live on (t-GH-688). Every
#: dev-org tmux command runs with ``tmux -L <this>``, so the operator's
#: default-server sessions are structurally unreachable: a removal can never
#: be the last session on the operator's server, and no operator-named
#: session can ever be matched. The operator sees the dev-org views with
#: ``tmux -L devorg-tmux attach -t devorg``.
DEVORG_TMUX_SERVER = "devorg-tmux"


def _as_int(value: str | None) -> int | None:
    """``value`` as an int, or ``None`` when it is not one."""
    if value is None or not value.isdigit():
        return None
    return int(value)


def _window_target(window_id: str) -> str:
    """A tmux window target for a window id (``window_id`` is ``@N``).

    tmux resolves a bare ``@N`` as a session name for some subcommands, so the
    window id is addressed through the exact ``devorg`` session it belongs to
    (``devorg:@N``) — the id, never the window's name or index (TMUX-R26).
    """
    return f"{DEVORG}:{window_id}"


#: Fields per line of ``list-windows``: id, index, role mark, issue mark.
_WINDOW_FIELDS = 4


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
                # Mark the session dev-org-owned at creation (t-GH-688): removal
                # ever happens only by this marker, never by name prefix, so an
                # operator session that happens to start with ``devorg-`` can
                # never be matched or killed. Best-effort: a failed mark keeps
                # the session (it simply will not be auto-removed).
                self.run(["tmux", "set-option", "-t", name, "@devorg_owned", "1"])
                if self.history_command:
                    rendered = self._render_history(row)
                    code, out = self.run(["tmux", "split-window", "-t", f"{name}:0", "-h", rendered])
                    if code != 0:
                        diagnostics.append(f"{name}: cannot create history pane: {out.strip()}")
            names.append(name)
        return names, diagnostics

    def remove_stale(self, active_names: list[str]) -> list[str]:
        """Kill dev-org-owned sessions that are no longer active; return removed names.

        A finished delivery leaves its tmux session behind, so the next
        reconcile would show it as "in flight" even though its delivery has
        ended (issue #216). This lists the existing sessions and removes every
        one that carries the dev-org ownership marker (``@devorg_owned``, set
        at creation) and is not among ``active_names`` — never by name prefix
        (t-GH-688: on 2026-12-11 a prefix match killed an operator's
        ``devorg-work`` session, and the server exit took every other session
        with it). On the dedicated server this is also structurally safe: the
        operator's server is a different socket. Best-effort and silent on
        failure, matching the reconciler's contract: a tmux problem never
        fails the delivery. After a removal the server is re-checked, so a
        removal that took the whole (dev-org) server down is visible.
        """
        active = set(active_names)
        removed: list[str] = []
        code, out = self.run(["tmux", "list-sessions", "-F", "#{session_name} #{@devorg_owned}"])
        if code != 0:
            return removed  # cannot list; leave sessions alone
        for line in out.splitlines():
            name, _, owned = line.partition(" ")
            if owned == "1" and name not in active:
                self.run(["tmux", "kill-session", "-t", name])
                removed.append(name)
        if removed:
            # The server must survive a removal pass (AC t-GH-688): if the
            # last dev-org session was the last on this server, the server
            # exited — a later reconcile would recreate it, but the pass
            # records it instead of pretending nothing happened.
            code, _ = self.run(["tmux", "list-sessions", "-F", "#{session_name}"])
            if code != 0:
                removed.append("__server_exited__")
        return removed

    def remove_ended(self, name: str) -> str | None:
        """Remove one ended delivery's own session; return why it stayed, or ``None``.

        Only a session carrying the ownership marker is removed (t-GH-688). A
        missing session or server leaves nothing to remove (t-GH-1302).
        """
        code, out = self.run(["tmux", "display-message", "-p", "-t", name, "#{@devorg_owned}"])
        if code != 0 or out.strip() != "1":
            return None
        code, out = self.run(["tmux", "kill-session", "-t", name])
        if code != 0 and self._exists(name):
            return out.strip() or "tmux kill-session failed"
        return None

    def write_window_drawn(
        self,
        target: str,
        state: str,
        mark: str,
        *,
        drawn_at: int | None = None,
    ) -> list[str]:
        """Record one window's state, mark, and its drawing time (TMUX-R7, R8).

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
            "@devorg_state": tmux_views.clean_text(state),
            "@devorg_mark": tmux_views.clean_text(mark),
            "@devorg_drawn": str(moment),
        }
        for key, value in values.items():
            code, out = self.run(["tmux", "set-option", "-w", "-t", target, key, value])
            if code != 0:
                diagnostics.append(f"{target}: cannot set {key}: {out.strip()}")
        return diagnostics

    def install_status_line(self, head: str) -> list[str]:
        """Write line 1 of ``dev-org status`` as the session's ``@devorg_head``.

        The status line shows this head — word for word, never cut — followed
        by the windows (TMUX-R5). The head is drawn with control characters as
        ``?`` and every ``#`` doubled, because the session's own status format
        will read it as a value and tmux must not treat it as a format escape
        (TMUX-R7). dev-org writes only its own session's option, never a global
        one and never the operator's. A failure is a diagnostic, never raised.
        """
        value = tmux_views.doubled(tmux_views.clean_text(head))
        code, out = self.run(["tmux", "set-option", "-t", DEVORG, "@devorg_head", value])
        if code != 0:
            return [f"{DEVORG}: cannot set @devorg_head: {out.strip()}"]
        return []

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

    # --- The one-session frame (TMUX-R1, TMUX-R2, TMUX-R4, TMUX-R26) ---
    #
    # Slice #408 (issue #377): the spec's `devorg` session with one window per
    # delivery. Today dev-org still makes a `devorg-<task>` session per
    # delivery; these methods lay the single-session structure a delivery is
    # bound into, leaving the legacy per-delivery sessions for the migration
    # slice to drop.

    def ensure_devorg_frame(self) -> list[str]:
        """Make the one ``devorg`` session with window 0 = ``status`` and window 1 = ``loop``.

        ``TMUX-R1`` — while the loop runs and a tmux server is up, exactly one
        session named ``devorg`` exists. ``TMUX-R2`` — windows 0 and 1 are
        ``status`` and ``loop`` whatever the operator's ``base-index``;
        ``renumber-windows off`` is set so an index never moves; each window
        carries its identity in ``@devorg_view``. ``TMUX-R4`` — a window's
        name carries no state, so the fixed role name is written once and the
        marks live in options. A failure is reported, never raised. Returns
        diagnostics.
        """
        return (
            self._ensure_devorg_session()
            + self._ensure_role_window("status", 0)
            + self._ensure_role_window("loop", 1)
        )

    def ensure_issue_window(self, issue: int) -> tuple[str | None, list[str]]:
        """Give one issue its delivery window; return ``(window_id, diagnostics)``.

        ``TMUX-R2`` — a delivery window is named by its issue number and sits
        at the index of that number; when that index is taken (as for issue
        #1, whose numeric index is the ``loop`` window) it takes the first
        free index above 99 and keeps its name. No issue ever has two windows,
        so an existing window with ``@devorg_issue == <issue>`` is returned
        instead of a second one. ``TMUX-R26`` — the window is found by
        ``@devorg_issue`` and addressed by its window id. ``TMUX-R4`` — the
        name is the issue number alone. A failure is a diagnostic with
        ``window_id`` ``None``, never raised.
        """
        existing = self._window_for(issue=issue)[0]
        if existing is not None:
            return existing, []
        index = self._free_index(issue)
        window_id, created = self._spawn_window(str(issue))
        if window_id is None:
            return None, [f"{DEVORG}: cannot create the window for issue {issue}: {created}"]
        diagnostics = self._place_window(window_id, index)
        code, out = self.run(
            ["tmux", "set-window-option", "-t", _window_target(window_id), "@devorg_issue", str(issue)]
        )
        if code != 0:
            diagnostics.append(f"{DEVORG}: cannot mark window {window_id}: {out.strip()}")
        return window_id, diagnostics

    def delivery_window_id(self, issue: int) -> str | None:
        """The delivery window id for one issue in ``devorg``, or None when it is gone.

        ``TMUX-R26`` — a window is found by its ``@devorg_issue`` mark, never
        by name or position, so this reads what dev-org itself marked.
        """
        return self._window_for(issue=issue)[0]

    def devorg_owned(self) -> bool:
        """Whether the running ``devorg`` session carries dev-org's ownership mark.

        ``TMUX-R25`` — a session named ``devorg`` without ``@devorg`` is the
        operator's, and dev-org must change, move or close none of it. True
        only when the session exists and ``@devorg`` is set to the ownership
        mark; False for the operator's session, and False when no ``devorg``
        session runs (nothing dev-org owns, so nothing may be touched).
        """
        code, _ = self.run(["tmux", "has-session", "-t", f"={DEVORG}"])
        if code != 0:
            return False
        code, value = self.run(["tmux", "show-options", "-v", "-q", "-t", DEVORG, "@devorg"])
        if code != 0:
            return False
        return value.strip() == OWNED_MARK

    def devorg_session_present(self) -> bool:
        """Whether a session named ``devorg`` runs on this server, marked or not."""
        code, _ = self.run(["tmux", "has-session", "-t", f"={DEVORG}"])
        return code == 0

    def operator_asked(self) -> bool:
        """Whether the operator has asked dev-org to lay out tmux (TMUX-R32).

        True only when the one ``devorg`` session exists and carries dev-org's
        ownership mark (``@devorg``). The explicit ask commands — ``dev-org
        attach`` and ``dev-org tmux --apply`` — are the only things that make
        it true; an automatic delivery, the loop, and ``dev-org start`` open
        no tmux session or window while it is False (TMUX-R32). Closing the
        ``devorg`` session (or its server) makes it False again, so dev-org
        opens nothing until it is asked again. It is never True for an
        operator's own ``devorg`` session (TMUX-R25): dev-org lays nothing
        into a session it did not mark. Bound to this instance's server, so a
        path counts only the session on the server it actually lays into.
        """
        return self.devorg_owned()

    def close_delivery_window(self, issue: int) -> list[str]:
        """Close one delivery window of dev-org's own; return diagnostics.

        ``TMUX-R25`` — dev-org closes only single windows it owns, and never a
        session or the whole server (TMUX-R22's ``cleanup.done`` closes the
        delivery window, never ``devorg``). ``TMUX-R26`` — the window is found
        by ``@devorg_issue`` and closed by its window id through ``=devorg``.
        ``TMUX-R3`` — the operator may have closed it sooner; a window that is
        already gone is a true nothing, not a fault.
        """
        window_id, _ = self._window_for(issue=issue)
        if window_id is None:
            return []
        code, out = self.run(["tmux", "kill-window", "-t", _window_target(window_id)])
        if code != 0:
            return [f"{DEVORG}: cannot close window for issue {issue}: {out.strip()}"]
        return []

    def reconcile(self, issues_with_windows: Sequence[int]) -> tuple[list[str], list[str]]:
        """Put the one ``devorg`` session in order; return ``(windows, diagnostics)``.

        ``TMUX-R22``/``TMUX-R23`` — while the loop runs and a tmux server is
        up, the caller calls this at least every 5 seconds: it lays the frame
        (``status``/``loop``), opens a window for every issue that carries one
        (from its ``delivery.started``) and closes the window of every issue
        that no longer does (a merged, cleaned-up delivery, ``cleanup.done``),
        so the session comes back at once as a new one when the whole ``devorg``
        session is closed. The caller decides the issue list from the log, so
        this method never guesses. It never starts a tmux server by itself:
        with no server up it reports a diagnostic and changes nothing
        (TMUX-R23). A window the operator closed comes back only because it is
        still in the caller's list (its state changed), never without a reason.
        """
        diagnostics: list[str] = []
        # A session named `devorg` the operator made is left alone (TMUX-R25):
        # dev-org changes nothing it did not mark, so the loop runs without
        # tmux rather than claim another owner's session.
        if self.devorg_session_present() and not self.devorg_owned():
            diagnostics.append(f"{DEVORG}: a session named {DEVORG} exists and dev-org did not make it")
            return [], diagnostics
        diagnostics.extend(self.ensure_devorg_frame())
        wanted = list(issues_with_windows)
        windows: list[str] = []
        for issue in wanted:
            window_id, issue_diagnostics = self.ensure_issue_window(issue)
            diagnostics.extend(issue_diagnostics)
            if window_id is not None:
                windows.append(window_id)
        # Close windows of issues no longer to be shown, one owned window at a
        # time; the ``devorg`` session and the server are never touched.
        for _, _, role, win_issue in self._windows():
            if role is None and win_issue is not None and win_issue not in wanted:
                diagnostics.extend(self.close_delivery_window(win_issue))
        return windows, diagnostics

    def _ensure_devorg_session(self) -> list[str]:
        """Create the ``devorg`` session when absent and pin its numbering."""
        diagnostics: list[str] = []
        code, _ = self.run(["tmux", "has-session", "-t", f"={DEVORG}"])
        if code != 0:
            code, out = self.run(["tmux", "new-session", "-d", "-s", DEVORG, "-n", "status"])
            if code != 0:
                return [f"{DEVORG}: cannot create the session: {out.strip()}"]
            code, out = self.run(["tmux", "set-option", "-t", DEVORG, "@devorg", OWNED_MARK])
            if code != 0:
                diagnostics.append(f"{DEVORG}: cannot mark the session owned: {out.strip()}")
        code, out = self.run(["tmux", "set-option", "-t", DEVORG, "renumber-windows", "off"])
        if code != 0:
            diagnostics.append(f"{DEVORG}: cannot pin renumber-windows: {out.strip()}")
        # TMUX-R20: a window with several clients of different widths follows
        # the one used last, never the widest. It is a session option, set on
        # dev-org's own session only, never the operator's configuration.
        code, out = self.run(["tmux", "set-option", "-t", DEVORG, "window-size", "latest"])
        if code != 0:
            diagnostics.append(f"{DEVORG}: cannot set window-size latest: {out.strip()}")
        return diagnostics

    def _ensure_role_window(self, role: str, index: int) -> list[str]:
        """Make the ``status``/``loop`` window sit at its fixed index with its mark.

        A role window is claimed by ``@devorg_view``. When none is marked, an
        unclaimed window already at the fixed index (the fresh session's
        initial window) is reused rather than duplicated; otherwise a new
        window is created and moved to the index. The mark and the index are
        then set exactly, so the role and screen never disagree (TMUX-R7). A
        role with a ``window_commands`` entry runs that command in its pane
        (TMUX-R13); a reused initial window is respawned onto it.
        """
        diagnostics: list[str] = []
        command = self._role_command(role)
        window_id = self._window_for(role=role)[0]
        reused = False
        if window_id is None:
            window_id = self._first_unclaimed()
            reused = window_id is not None
        if window_id is None:
            spawned, created = self._spawn_window(role, command)
            if spawned is None:
                diagnostics.append(f"{DEVORG}: cannot create the {role} window: {created}")
            else:
                window_id = spawned
        at_index = self._index_of(window_id) if window_id is not None else None
        if window_id is not None and at_index != index:
            diagnostics.extend(self._place_window(window_id, index))
        if window_id is not None:
            code, out = self.run(
                ["tmux", "set-window-option", "-t", _window_target(window_id), "@devorg_view", role]
            )
            if code != 0:
                diagnostics.append(f"{DEVORG}: cannot mark {role}: {out.strip()}")
        if window_id is not None and command is not None and reused:
            code, out = self.run(
                ["tmux", "respawn-pane", "-t", f"{_window_target(window_id)}.0", "-k", command]
            )
            if code != 0:
                diagnostics.append(f"{DEVORG}: cannot start the {role} view: {out.strip()}")
        return diagnostics

    def _role_command(self, role: str) -> str | None:
        """The pane command a role window runs, or None for a plain shell."""
        return self.window_commands.get(role)

    def _spawn_window(self, name: str, command: str | None = None) -> tuple[str | None, str]:
        """Create a new ``devorg`` window named ``name``; return ``(id, error)``.

        A window is created at the next free index and returned by its window
        id (``new-window -P``), never by name or position (TMUX-R26); the caller
        places it at its final index with ``_place_window``. ``command``, when
        given, is what its pane runs (TMUX-R13).
        """
        base = ["tmux", "new-window", "-d", "-P", "-F", "#{window_id}", "-t", f"={DEVORG}", "-n", name]
        if command is not None:
            base.append(command)
        code, out = self.run(base)
        if code != 0:
            return None, out.strip()
        window_id = out.strip()
        # a window dev-org makes carries the ownership mark (TMUX-R25), so a
        # later pass knows it belongs to dev-org and only it is ever changed.
        mark_code, mark_out = self.run(
            ["tmux", "set-window-option", "-t", _window_target(window_id), "@devorg", OWNED_MARK]
        )
        if mark_code != 0:
            return None, f"cannot mark window owned: {mark_out.strip()}"
        return window_id, ""

    def _place_window(self, window_id: str, index: int) -> list[str]:
        """Move one window (by its id) to ``index``; return diagnostics.

        ``TMUX-R2`` — an index is fixed once ``renumber-windows off`` is set.
        ``TMUX-R26`` — the destination is exact ``=devorg``; the window is
        addressed by its window id.
        """
        code, out = self.run(["tmux", "move-window", "-s", window_id, "-t", f"={DEVORG}:{index}"])
        if code != 0:
            return [f"{DEVORG}: cannot place a window at index {index}: {out.strip()}"]
        return []

    def _windows(self) -> list[tuple[str, int, str | None, int | None]]:
        """Every window of the ``devorg`` session as ``(id, index, role, issue)``.

        Read once so a reconciler sees a stable picture. A window carries its
        identity in ``@devorg_view`` (role) or ``@devorg_issue`` (delivery);
        ``TMUX-R26`` finds a window by those marks, never by name or position.
        """
        code, out = self.run(
            [
                "tmux",
                "list-windows",
                "-t",
                f"={DEVORG}",
                "-F",
                "#{window_id}|#{window_index}|#{@devorg_view}|#{@devorg_issue}",
            ]
        )
        if code != 0:
            return []
        windows: list[tuple[str, int, str | None, int | None]] = []
        for line in out.splitlines():
            parts = line.split("|")
            if len(parts) < _WINDOW_FIELDS:
                continue
            windows.append(
                (
                    parts[0],
                    _as_int(parts[1]) or 0,
                    (parts[2] or None),
                    _as_int(parts[3]),
                )
            )
        return windows

    def _window_for(
        self, *, role: str | None = None, issue: int | None = None
    ) -> tuple[str | None, int | None]:
        """One window's ``(id, index)`` by its identity mark, or ``(None, None)``."""
        for window_id, index, win_role, win_issue in self._windows():
            if role is not None and win_role == role:
                return window_id, index
            if issue is not None and win_issue == issue:
                return window_id, index
        return None, None

    def _index_of(self, window_id: str | None) -> int | None:
        """The current index of one window id, or ``None`` when it is gone."""
        if window_id is None:
            return None
        for win_id, index, _role, _issue in self._windows():
            if win_id == window_id:
                return index
        return None

    def _first_unclaimed(self) -> str | None:
        """A ``devorg`` window dev-org has not yet claimed, or ``None``.

        The fresh session's initial window is unclaimed and should become the
        ``status`` (or ``loop`` when it is the only one) window rather than be
        duplicated; it may sit at any index, since the operator's ``base-index``
        places it where it likes (TMUX-R2).
        """
        for window_id, _index, win_role, win_issue in self._windows():
            if win_role is None and win_issue is None:
                return window_id
        return None

    def _free_index(self, issue: int) -> int:
        """The index a delivery window for ``issue`` should sit at.

        Its own number when free; otherwise the first free index above 99, so
        an issue whose number is already taken (issue #1, held by ``loop``)
        keeps its name at a high index (TMUX-R2).
        """
        taken = {index for _, index, _, _ in self._windows()}
        if issue not in taken:
            return issue
        index = 100
        while index in taken:
            index += 1
        return index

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


__all__ = [
    "DEVORG",
    "OWNED_MARK",
    "TmuxResult",
    "TmuxSessions",
    "tmux_available",
    "tmux_meets_requirements",
    "tmux_version",
]
