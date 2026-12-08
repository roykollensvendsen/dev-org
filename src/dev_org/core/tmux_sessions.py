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

import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core import tmux_views

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import datetime

    from dev_org.core.log import LogRecord

#: How a tmux command answers: (exit code, combined output).
TmuxResult = tuple[int, str]

#: The name of the one session the spec's tmux surface lives in (TMUX-R1).
DEVORG = "devorg"

#: The ownership mark dev-org puts on its own session and every window (TMUX-R25,
#: ``dev-org changes, moves and closes only what carries ``@devorg``). Its value
#: is the version of this surface (``tmux list-windows -a -f '#{@devorg}'`` finds
#: every window dev-org owns). A session named ``devorg`` without the mark is the
#: operator's.
DEVORG_MARK = "@devorg"
DEVORG_MARK_VALUE = "1"

#: The tmux version dev-org needs, 3.2 or newer (TMUX-R28: an older one is
#: treated as missing).
MIN_TMUX = (3, 2)

#: The lowest tmux version string, ``tmux 3.2a``: the number, then any letter.
_VERSION = re.compile(r"^tmux (\d+)\.(\d+)[a-z0-9]*.*$")


@dataclass(frozen=True)
class TmuxProbe:
    """What tmux offers this machine, and whose the ``devorg`` session is.

    ``present`` is whether a tmux binary exists; ``version_ok`` whether it is
    :data:`MIN_TMUX` or newer (an older one counts as it being absent, TMUX-R28).
    ``server_up`` is whether a tmux server is reachable right now; the ordering
    never starts one itself (TMUX-R23). ``ours`` is whether a session named
    ``devorg`` exists and carries ``@devorg``; ``operators`` whether it exists
    but is unmarked — the operator's own, which dev-org never touches (TMUX-R25).
    ``missing_reason`` says, in one line, why tmux offers nothing, for doctor.
    """

    present: bool
    version_ok: bool
    server_up: bool
    ours: bool
    operators: bool
    missing_reason: str = ""


class _ProbeResult:
    """The answer one probe run returns to the attaching caller.

    ``mode`` is one of ``attached``, ``missing``, ``old``, ``operators``,
    ``no_server`` or ``switched``; ``diagnostics`` are the ordering's own words
    about tmux problems, which the caller folds into its message.
    """

    __slots__ = ("mode", "diagnostics")

    def __init__(self, mode: str, diagnostics: list[str]) -> None:
        self.mode = mode
        self.diagnostics = diagnostics


def _tmux_version() -> tuple[int, int] | None:
    """tmux's version as ``(major, minor)``, or None when it cannot be read."""
    binary = shutil.which("tmux")
    if binary is None:
        return None
    try:
        done = subprocess.run(  # noqa: S603 - tmux with our own argument
            [binary, "-V"], capture_output=True, text=True, check=False, timeout=15
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _VERSION.match((done.stdout + done.stderr).strip())
    if match is None:
        return None
    return (int(match.group(1)), int(match.group(2)))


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


def _inside_tmux() -> bool:
    """Whether this process runs inside a tmux client (``TMUX`` is set).

    ``dev-org attach`` switches the calling client when it is inside tmux and
    attaches a new one otherwise (TMUX-R21). The variable tmux sets in every
    pane names that client's server and pane; its presence is the one reliable
    sign of being inside.
    """
    return bool(os.environ.get("TMUX"))


def _default_server_up() -> bool:
    """Whether the default tmux server is running, without starting one.

    Every tmux command starts a server when none is running, so the probe
    never runs one to find out (TMUX-R23: the loop never starts a tmux server
    by itself). It reads whether the default socket file exists instead; a
    running server owns that socket. The socket lives at
    ``$TMUX_TMPDIR/tmux-$UID/default`` (or ``/tmp`` when unset), the same
    place tmux looks for it without an explicit ``-S``.
    """
    base = os.environ.get("TMUX_TMPDIR") or "/tmp"
    return os.path.exists(os.path.join(base, f"tmux-{os.getuid()}", "default"))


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
        server_up: Callable[[], bool] | None = None,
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

        ``server_up`` is how the life-cycle probe tells whether a tmux server
        is reachable without starting one (TMUX-R23). The default looks for the
        default socket file; a test that runs its own private server passes a
        probe of that socket, so the check stays honest and never starts tmux.
        """
        self.run = run or self._run
        self.view_command = view_command
        self.history_command = history_command
        self._server_up_probe = server_up if server_up is not None else _default_server_up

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

    # --- The life cycle and the attach command (TMUX-R21 to R25, R28, R30) ---
    #
    # Slice #412: while the loop runs and a tmux server is up, the loop puts
    # the `devorg` session in order at least every 5 seconds (TMUX-R23), and
    # `dev-org attach` moves the operator there. Ownership (TMUX-R25) is the
    # `@devorg` mark: dev-org touches only what it marked, never the operator's
    # session of the same name, and it never starts a tmux server itself.

    def probe(self) -> TmuxProbe:
        """What tmux offers, and whose the ``devorg`` session is (TMUX-R25/R28).

        A probe never starts a tmux server: ``server_up`` reads whether one is
        already reachable (a ``list-sessions`` against the running server), and
        ``ours``/``operators`` distinguish dev-org's marked session from the
        operator's unmarked one of the same name. Missing or too-old tmux is
        reported once by the caller, never as an error that stops anything.
        """
        version = _tmux_version()
        present = version is not None
        version_ok = present and version >= MIN_TMUX
        if not present:
            return TmuxProbe(False, False, False, False, False, "tmux is not installed")
        if not version_ok:
            assert version is not None  # noqa: S101 - present above
            return TmuxProbe(
                True, False, False, False, False, f"tmux {version[0]}.{version[1]} is older than 3.2"
            )
        # A server is never started to find out whether one is up: the injected
        # probe (default: the default socket file) answers that (TMUX-R23).
        server_up = self._server_up_probe()
        ours = operators = False
        if server_up:
            ours, operators = self._ownership()
        return TmuxProbe(
            present=True,
            version_ok=True,
            server_up=server_up,
            ours=ours,
            operators=operators,
        )

    def _ownership(self) -> tuple[bool, bool]:
        """Whether the ``devorg`` session is dev-org's, and whether the operator's.

        A session named ``devorg`` that exists and carries ``@devorg`` is
        dev-org's (``ours``); one that exists but is unmarked is the operator's
        (``operators``). dev-org never changes the operator's session and never
        creates a second session of the same name (TMUX-R25, TMUX-R2).
        """
        code, _ = self.run(["tmux", "has-session", "-t", f"={DEVORG}"])
        if code != 0:
            return False, False
        code, out = self.run(
            ["tmux", "show-options", "-v", "-t", DEVORG, "-q", DEVORG_MARK]
        )
        if code == 0 and out.strip():
            return True, False
        return False, True

    def keep_in_order(
        self,
        records: Sequence[LogRecord],
        *,
        read_at: datetime,
        may_start_server: bool = False,
    ) -> _ProbeResult:
        """Put the ``devorg`` session in order from the log; never start tmux.

        TMUX-R23 — while the loop runs and a tmux server is up, this is called
        at least every 5 seconds. It creates what is missing (the frame, and a
        window for each issue whose delivery is open), reuses a session that
        carries ``@devorg``, closes single windows of its own for deliveries
        whose clean-up ended them, brings back a whole closed session as a new
        one, and restarts dead views. It never starts a tmux server (TMUX-R23),
        never stops the server or closes a session (TMUX-R25), and closes only
        single windows it made. A missing or old tmux is reported once, never
        an error (TMUX-R30).

        ``may_start_server`` is True only for ``dev-org attach``, which TMUX-R1
        explicitly allows to start a tmux server; the loop always leaves it
        False. Returns the probe result describing what happened.
        """
        probe = self.probe()
        if not probe.present or not probe.version_ok:
            return _ProbeResult("missing" if not probe.present else "old", [probe.missing_reason])
        if probe.operators:
            return _ProbeResult("operators", ["a session named devorg exists, and dev-org did not make it"])
        if not probe.server_up and not may_start_server:
            return _ProbeResult("no_server", ["no tmux server is running; the loop orders nothing"])
        diagnostics: list[str] = []
        diagnostics.extend(self.ensure_devorg_frame())
        wanted = tmux_views.open_window_issues(records)
        seen: set[int] = set()
        for window_id, _index, role, issue in self._windows():
            if issue is not None:
                seen.add(issue)
            if role is None and issue is not None and issue not in wanted:
                # A delivery window whose issue has ended: close it, but only this
                # one window — never the session, and never a role window (TMUX-R25).
                code, out = self.run(["tmux", "kill-window", "-t", _window_target(window_id)])
                if code != 0:
                    diagnostics.append(f"{DEVORG}: cannot close window {window_id}: {out.strip()}")
        for issue in wanted:
            if issue in seen:
                continue
            _window_id, issue_diagnostics = self.ensure_issue_window(issue)
            diagnostics.extend(issue_diagnostics)
        return _ProbeResult("ordered", diagnostics)

    def attach(self, records: Sequence[LogRecord], issue: int | None, *, read_at: datetime) -> _ProbeResult:
        """Put the session in order, then switch the client or attach (TMUX-R21).

        First the session is ordered (created, missing windows opened, dead
        views started), so an attach never lands on an empty or half-built
        ``devorg``. Inside tmux the calling client is switched with
        ``switch-client``; outside, ``attach-session`` attaches it. With an
        issue, its window is selected (opening one when none exists); no other
        client is ever moved. The result's ``mode`` names what happened and
        carries the exit code the caller should return: ``switched`` or
        ``attached`` (0), ``missing`` or ``old`` (3), ``operators`` (4).
        """
        probe = self.probe()
        if not probe.present or not probe.version_ok:
            return _ProbeResult("missing" if not probe.present else "old", [probe.missing_reason])
        if probe.operators:
            return _ProbeResult("operators", ["a session named devorg exists, and dev-org did not make it"])
        result = self.keep_in_order(records, read_at=read_at, may_start_server=True)
        window_id: str | None = None
        if issue is not None:
            if tmux_views.opens_window(records, issue):
                window_id, _diag = self.ensure_issue_window(issue)
        # Switch the calling client, or attach a new one; never move another.
        if _inside_tmux():
            code, out = self.run(["tmux", "switch-client", "-t", f"={DEVORG}"])
            if code != 0:
                return _ProbeResult("failed", result.diagnostics + [f"{DEVORG}: cannot switch: {out.strip()}"])
            mode = "switched"
        else:
            code, out = self.run(["tmux", "attach-session", "-t", f"={DEVORG}"])
            if code != 0:
                return _ProbeResult("failed", result.diagnostics + [f"{DEVORG}: cannot attach: {out.strip()}"])
            mode = "attached"
        if window_id is not None:
            code, out = self.run(["tmux", "select-window", "-t", _window_target(window_id)])
            if code != 0:
                result.diagnostics.append(f"{DEVORG}: cannot show issue {issue}: {out.strip()}")
        return _ProbeResult(mode, result.diagnostics)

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
        diagnostics.extend(self._mark_window_owned(window_id))
        code, out = self.run(
            ["tmux", "set-window-option", "-t", _window_target(window_id), "@devorg_issue", str(issue)]
        )
        if code != 0:
            diagnostics.append(f"{DEVORG}: cannot mark window {window_id}: {out.strip()}")
        return window_id, diagnostics

    def _mark_window_owned(self, window_id: str) -> list[str]:
        """Put ``@devorg`` on one window so dev-org owns it (TMUX-R25).

        A window dev-org makes carries the ownership mark, so a later reconcile
        and attach can find and touch only what it marked — the exact-target
        rule (TMUX-R26) applied to ownership. A failure is a diagnostic, never
        raised.
        """
        code, out = self.run(
            ["tmux", "set-window-option", "-t", _window_target(window_id), DEVORG_MARK, DEVORG_MARK_VALUE]
        )
        if code != 0:
            return [f"{DEVORG}: cannot mark window {window_id}: {out.strip()}"]
        return []

    def _ensure_devorg_session(self) -> list[str]:
        """Create the ``devorg`` session when absent and pin its numbering.

        The session carries dev-org's own ``@devorg`` mark (TMUX-R25): that is
        what makes it dev-org's, so a later ``keep`` and ``attach`` can tell it
        from the operator's. It is set after creation and re-asserted each
        reconcile so the mark and the ownership never disagree (TMUX-R7).
        """
        diagnostics: list[str] = []
        code, _ = self.run(["tmux", "has-session", "-t", f"={DEVORG}"])
        if code != 0:
            code, out = self.run(["tmux", "new-session", "-d", "-s", DEVORG, "-n", "status"])
            if code != 0:
                return [f"{DEVORG}: cannot create the session: {out.strip()}"]
        code, out = self.run(["tmux", "set-option", "-t", DEVORG, "renumber-windows", "off"])
        if code != 0:
            diagnostics.append(f"{DEVORG}: cannot pin renumber-windows: {out.strip()}")
        code, out = self.run(["tmux", "set-option", "-t", DEVORG, DEVORG_MARK, DEVORG_MARK_VALUE])
        if code != 0:
            diagnostics.append(f"{DEVORG}: cannot mark the session {DEVORG_MARK}: {out.strip()}")
        return diagnostics

    def _ensure_role_window(self, role: str, index: int) -> list[str]:
        """Make the ``status``/``loop`` window sit at its fixed index with its mark.

        A role window is claimed by ``@devorg_view``. When none is marked, an
        unclaimed window already at the fixed index (the fresh session's
        initial window) is reused rather than duplicated; otherwise a new
        window is created and moved to the index. The mark and the index are
        then set exactly, so the role and screen never disagree (TMUX-R7).
        """
        diagnostics: list[str] = []
        window_id = self._window_for(role=role)[0]
        if window_id is None:
            window_id = self._first_unclaimed()
        if window_id is None:
            spawned, created = self._spawn_window(role)
            if spawned is None:
                diagnostics.append(f"{DEVORG}: cannot create the {role} window: {created}")
            else:
                window_id = spawned
        at_index = self._index_of(window_id) if window_id is not None else None
        if window_id is not None and at_index != index:
            diagnostics.extend(self._place_window(window_id, index))
        if window_id is not None:
            diagnostics.extend(self._mark_window_owned(window_id))
            code, out = self.run(
                ["tmux", "set-window-option", "-t", _window_target(window_id), "@devorg_view", role]
            )
            if code != 0:
                diagnostics.append(f"{DEVORG}: cannot mark {role}: {out.strip()}")
        return diagnostics

    def _spawn_window(self, name: str) -> tuple[str | None, str]:
        """Create a new ``devorg`` window named ``name``; return ``(id, error)``.

        A window is created at the next free index and returned by its window
        id (``new-window -P``), never by name or position (TMUX-R26); the caller
        places it at its final index with ``_place_window``.
        """
        code, out = self.run(
            ["tmux", "new-window", "-d", "-P", "-F", "#{window_id}", "-t", f"={DEVORG}", "-n", name]
        )
        if code != 0:
            return None, out.strip()
        window_id = out.strip()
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


__all__ = ["DEVORG", "DEVORG_MARK", "DEVORG_MARK_VALUE", "MIN_TMUX", "TmuxProbe", "TmuxResult", "TmuxSessions"]
