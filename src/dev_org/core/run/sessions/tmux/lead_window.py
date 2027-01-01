"""The ``lead`` window of the ``devorg`` session, while a lead session runs (TMUX-R31, issue #6347).

The words lane records the one lead session that answers the operator's
voice words (VOICE-R2, ``dev_org.core.run.sessions.lead_session``). While that record
holds, the ``devorg`` session has one window for it, named ``lead``, at the
first free index above 99, so it never clashes with a delivery window sitting
at its issue's number (TMUX-R3). Once the record is gone the window is
closed, and no other window is touched. The caller reads the record and says
which of the two it wants; this part only lays the window.
"""

from __future__ import annotations

from dev_org.core.run.sessions.tmux.names import DEVORG, window_target
from dev_org.core.run.sessions.tmux.status_line import StatusLine

#: The name of the lead window, and the role it carries in ``@devorg_view``.
LEAD = "lead"

#: The lowest index the lead window may take (TMUX-R31).
_LOWEST_INDEX = 100


class LeadWindow(StatusLine):
    """The ``devorg`` session's ``lead`` window, mixed into ``TmuxSessions``."""

    def order_lead_window(self, *, lead_recorded: bool) -> list[str]:
        """Open the lead window while a lead session is recorded, else close it; return diagnostics."""
        return self.open_lead_window() if lead_recorded else self.close_lead_window()

    def open_lead_window(self) -> list[str]:
        """Give the lead session its one window when it has none; return diagnostics.

        The window is found by its role mark ``@devorg_view == lead``, never
        by name or index (TMUX-R26), so a second pass makes no second window.
        A new window carries ``@devorg`` like every window dev-org makes, and
        runs the ``lead`` entry of ``window_commands`` when there is one.
        """
        if self._window_for(role=LEAD)[0] is not None:
            return []
        index = self._first_free_above_99()
        window_id, error = self._spawn_window(LEAD, self._role_command(LEAD))
        if window_id is None:
            return [f"{DEVORG}: cannot create the {LEAD} window: {error}"]
        # tmux may make the window at that very index (a base-index above 99),
        # and refuses a move onto the index a window already holds.
        placed = [] if self._index_of(window_id) == index else self._place_window(window_id, index)
        return placed + self._mark_role_window(window_id, LEAD)

    def close_lead_window(self) -> list[str]:
        """Close the lead window once the lead session's record is gone; return diagnostics.

        Only the window marked as the lead's is closed, by its id; a window
        already gone is a true nothing, and no other window is touched.
        """
        window_id = self._window_for(role=LEAD)[0]
        if window_id is None:
            return []
        code, out = self.run(["tmux", "kill-window", "-t", window_target(window_id)])
        if code != 0:
            return [f"{DEVORG}: cannot close the {LEAD} window: {out.strip()}"]
        return []

    def _first_free_above_99(self) -> int:
        """The first index above 99 that no window of the session holds."""
        taken = {index for _, index, _, _ in self._windows()}
        index = _LOWEST_INDEX
        while index in taken:
            index += 1
        return index


__all__ = ["LEAD", "LeadWindow"]
