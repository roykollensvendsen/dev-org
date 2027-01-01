"""The status line of the ``devorg`` session: what needs the operator (TMUX-R5, issue #5614).

Window 0 runs ``dev-org status --watch``, whose first row is line 1 of
``dev-org status``. The line shown at the bottom is that row, so the two never
disagree and the loop does not read the board a second time for it.
"""

from __future__ import annotations

import re

from dev_org.core.observe.views.views import windows
from dev_org.core.run.sessions.tmux.frame import DevorgFrame
from dev_org.core.run.sessions.tmux.names import DEVORG, session_option_target, window_target

#: Line 1 of ``dev-org status``: an alarm when one holds, then the count. A
#: pane shows other words before its first drawing, and those are never taken.
_LINE_ONE = re.compile(r"(?:[A-Za-z ]+: )?(?:at least )?\d+ needs? you")

#: What makes the session draw its head at the left. tmux cuts the left part at
#: ten columns unless told otherwise, and line 1 is never cut (TMUX-R5).
_LAYOUT = {"status": "on", "status-left": "#{@devorg_head} ", "status-left-length": "200"}


class StatusLine(DevorgFrame):
    """The ``devorg`` session's status line, mixed into ``TmuxSessions``."""

    def show_line_one(self) -> list[str]:
        """Show window 0's line 1 on the status line; return diagnostics.

        Before window 0 has drawn, or while it shows anything else, the status
        line keeps the words it has.
        """
        window_id = self._window_for(role="status")[0]
        if window_id is None:
            return []
        # -J joins a row the pane was too narrow for, so the words come whole.
        code, out = self.run(
            ["tmux", "capture-pane", "-p", "-J", "-t", f"{window_target(window_id)}.{{top-left}}"]
        )
        if code != 0:
            return [f"{DEVORG}: cannot read the status window: {out.strip()}"]
        row = out.partition("\n")[0].rstrip()
        return self.install_status_line(row) if _LINE_ONE.fullmatch(row) else []

    def install_status_line(self, head: str) -> list[str]:
        """Write ``head`` as the session's ``@devorg_head`` and have the status line show it.

        The head is drawn with control characters as ``?`` and every ``#``
        doubled, so tmux never treats it as a format escape (TMUX-R7). dev-org
        writes only its own session's options, never a global one, and leaves
        an option that already holds its value alone. A failure is a
        diagnostic, never raised.
        """
        wanted = {"@devorg_head": windows.doubled(windows.clean_text(head)), **_LAYOUT}
        diagnostics: list[str] = []
        for key, value in wanted.items():
            diagnostics.extend(self._set_when_changed(key, value))
        return diagnostics

    def _set_when_changed(self, key: str, value: str) -> list[str]:
        """Set one option of the ``devorg`` session unless it already holds ``value``."""
        code, held = self.run(["tmux", "show-options", "-v", "-q", "-t", session_option_target(), key])
        if code == 0 and held.removesuffix("\n") == value:
            return []
        code, out = self.run(["tmux", "set-option", "-t", session_option_target(), key, value])
        if code != 0:
            return [f"{DEVORG}: cannot set {key}: {out.strip()}"]
        return []
