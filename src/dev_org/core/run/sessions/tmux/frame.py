"""The one ``devorg`` session with its fixed and delivery windows (issue #2142).

Split out of the session class so no file of the tmux folder passes 400
lines. ``TmuxSessions`` takes these methods from ``DevorgFrame``; the frame
runs every tmux command through the session's own ``run``, so it reaches
only the server that object is bound to.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.run.sessions.tmux import own
from dev_org.core.run.sessions.tmux.names import (
    DEVORG,
    OWNED_MARK,
    TmuxResult,
    as_int,
    session_option_target,
    session_target,
    window_target,
)
from dev_org.core.run.sessions.tmux.transcript_pane import fit_transcript_pane

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

#: Fields per line of ``list-windows``: id, index, role mark, issue mark.
_WINDOW_FIELDS = 4


class DevorgFrame:
    """The ``devorg`` session's frame, mixed into ``TmuxSessions``."""

    run: Callable[[list[str]], TmuxResult]
    window_commands: dict[str, str]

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
        window_id, diagnostics = self._find_or_open_issue_window(issue)
        transcript = self.window_commands.get("transcript")
        if window_id is not None and transcript is not None:  # TMUX-R20: the right pane from 120 columns
            diagnostics += fit_transcript_pane(self.run, window_id, transcript.replace("{issue}", str(issue)))
        return window_id, diagnostics

    def _find_or_open_issue_window(self, issue: int) -> tuple[str | None, list[str]]:
        """The issue's window, opened, placed and marked when it has none yet."""
        existing = self._window_for(issue=issue)[0]
        if existing is not None:
            return existing, []
        index = self._free_index(issue)
        window_id, created = self._spawn_window(str(issue))
        if window_id is None:
            return None, [f"{DEVORG}: cannot create the window for issue {issue}: {created}"]
        diagnostics = self._place_window(window_id, index)
        code, out = self.run(
            ["tmux", "set-window-option", "-t", window_target(window_id), "@devorg_issue", str(issue)]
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
        code, _ = self.run(["tmux", "has-session", "-t", session_target()])
        if code != 0:
            return False
        code, value = self.run(["tmux", "show-options", "-v", "-q", "-t", session_option_target(), "@devorg"])
        if code != 0:
            return False
        return value.strip() == OWNED_MARK

    def devorg_session_present(self) -> bool:
        """Whether a session named ``devorg`` runs on this server, marked or not."""
        code, _ = self.run(["tmux", "has-session", "-t", session_target()])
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
        code, out = self.run(["tmux", "kill-window", "-t", window_target(window_id)])
        if code != 0:
            return [f"{DEVORG}: cannot close window for issue {issue}: {out.strip()}"]
        return []

    def reconcile(self, issues_with_windows: Sequence[int]) -> tuple[list[str], list[str]]:
        """Put the one ``devorg`` session in order; return ``(windows, diagnostics)``.

        ``TMUX-R22``/``TMUX-R23`` — while the loop runs and a tmux server is
        up, the caller calls this at least every 5 seconds: it lays the frame
        (``status``/``loop``), opens a window for every issue in the list
        (those with a live attempt, ``dev_org.core.run.sessions.tmux.live``) and closes
        every other delivery window dev-org marked, however its delivery ended,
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
        diagnostics.extend(self._close_unwanted(set(wanted)))
        return windows, diagnostics

    def delivery_window_count(self) -> int:
        """How many delivery windows (``@devorg_issue`` set, no role) the ``devorg`` session holds."""
        return sum(1 for _, _, role, issue in self._windows() if role is None and issue is not None)

    def _close_unwanted(self, wanted: set[int]) -> list[str]:
        """Close every delivery window whose issue is not in ``wanted``; return diagnostics.

        The windows are read once and closed by id, so a session with
        thousands of leftovers is cleared in one pass (issue #5119). A role
        window, the ``devorg`` session and the server are never touched.
        """
        diagnostics: list[str] = []
        for window_id, _, role, issue in self._windows():
            if role is not None or issue is None or issue in wanted:
                continue
            code, out = self.run(["tmux", "kill-window", "-t", window_target(window_id)])
            if code != 0:
                diagnostics.append(f"{DEVORG}: cannot close window for issue {issue}: {out.strip()}")
        return diagnostics

    def _ensure_devorg_session(self) -> list[str]:
        """Create the ``devorg`` session when absent and pin its numbering."""
        diagnostics: list[str] = []
        code, _ = self.run(["tmux", "has-session", "-t", session_target()])
        if code != 0:
            first = ["new-session", "-d", "-P", "-F", "#{window_id}", "-s", DEVORG, "-n", "status"]
            code, out = self.run(["tmux", *first])
            if code != 0:
                return [f"{DEVORG}: cannot create the session: {out.strip()}"]
            refused = own.mark_owned(self.run, out.strip())
            if refused is not None:
                diagnostics.append(f"{DEVORG}: cannot mark the first window owned: {refused}")
            code, out = self.run(["tmux", "set-option", "-t", session_option_target(), "@devorg", OWNED_MARK])
            if code != 0:
                diagnostics.append(f"{DEVORG}: cannot mark the session owned: {out.strip()}")
        code, out = self.run(["tmux", "set-option", "-t", session_option_target(), "renumber-windows", "off"])
        if code != 0:
            diagnostics.append(f"{DEVORG}: cannot pin renumber-windows: {out.strip()}")
        # TMUX-R20: a window with several clients of different widths follows
        # the one used last, never the widest. It is a session option, set on
        # dev-org's own session only, never the operator's configuration.
        code, out = self.run(["tmux", "set-option", "-t", session_option_target(), "window-size", "latest"])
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
        command = self._role_command(role)
        window_id, reused, diagnostics = self._find_or_make_role_window(role, command)
        if window_id is None:
            return diagnostics
        if self._index_of(window_id) != index:
            diagnostics.extend(self._place_window(window_id, index))
        diagnostics.extend(self._mark_role_window(window_id, role))
        if reused and command is not None:
            diagnostics.extend(self._start_role_command(window_id, role, command))
        return diagnostics

    def _find_or_make_role_window(self, role: str, command: str | None) -> tuple[str | None, bool, list[str]]:
        """The window for ``role`` as ``(id, reused, diagnostics)``; the id is None when none could be made.

        ``reused`` is true only for an unclaimed window taken over, whose pane
        does not run ``command`` yet; a new window starts with it.
        """
        window_id = self._window_for(role=role)[0]
        if window_id is not None:
            return window_id, False, []
        window_id = self._first_unclaimed()
        if window_id is not None:
            return window_id, True, []
        window_id, error = self._spawn_window(role, command)
        if window_id is None:
            return None, False, [f"{DEVORG}: cannot create the {role} window: {error}"]
        return window_id, False, []

    def _mark_role_window(self, window_id: str, role: str) -> list[str]:
        """Claim one window for ``role`` in ``@devorg_view``; return diagnostics."""
        code, out = self.run(
            ["tmux", "set-window-option", "-t", window_target(window_id), "@devorg_view", role]
        )
        if code != 0:
            return [f"{DEVORG}: cannot mark {role}: {out.strip()}"]
        return []

    def _start_role_command(self, window_id: str, role: str, command: str) -> list[str]:
        """Replace what a reused window's pane runs with ``command``; return diagnostics."""
        code, out = self.run(["tmux", "respawn-pane", "-t", f"{window_target(window_id)}.0", "-k", command])
        if code != 0:
            return [f"{DEVORG}: cannot start the {role} view: {out.strip()}"]
        return []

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
        base = ["tmux", "new-window", "-d", "-P", "-F", "#{window_id}", "-t", session_target(), "-n", name]
        if command is not None:
            base.append(command)
        code, out = self.run(base)
        if code != 0:
            return None, out.strip()
        window_id = out.strip()
        # a window dev-org makes carries the ownership mark (TMUX-R25), so a
        # later pass knows it belongs to dev-org and only it is ever changed.
        refused = own.mark_owned(self.run, window_id)
        if refused is not None:
            return None, f"cannot mark window owned: {refused}"
        return window_id, ""

    def _place_window(self, window_id: str, index: int) -> list[str]:
        """Move one window (by its id) to ``index``; return diagnostics.

        ``TMUX-R2`` — an index is fixed once ``renumber-windows off`` is set.
        ``TMUX-R26`` — the destination is exact ``=devorg``; the window is
        addressed by its window id. ``TMUX-R24`` — ``-d`` keeps the current
        window: without it the moved window became current, and the next
        start wrote ``window-size`` onto that delivery's window.
        """
        code, out = self.run(
            ["tmux", "move-window", "-d", "-s", window_id, "-t", f"{session_target()}:{index}"]
        )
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
                session_target(),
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
                    as_int(parts[1]) or 0,
                    (parts[2] or None),
                    as_int(parts[3]),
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
        """A window of dev-org's own with no role or issue yet, or ``None``.

        The fresh session's first window carries ``@devorg`` and becomes a role
        window at any index (TMUX-R2); the operator's is never taken (TMUX-R25).
        """
        for window_id, _index, win_role, win_issue in self._windows():
            if win_role is None and win_issue is None and own.carries_mark(self.run, window_id):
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
