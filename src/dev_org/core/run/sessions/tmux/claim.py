"""Claiming an unmarked ``devorg`` session on dev-org's own server (issue #5170).

TMUX-R25 keeps an unmarked ``devorg`` session for the operator. That rule was
written for the operator's default server. The dedicated server (t-GH-688)
holds nothing of the operator's, so there a ``devorg`` session whose windows
carry dev-org's window mark is dev-org's own, even without the session mark.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.run.sessions.tmux.names import DEVORG, DEVORG_TMUX_SERVER, OWNED_MARK, session_option_target

if TYPE_CHECKING:
    from dev_org.core.run.sessions.tmux.frame import DevorgFrame


def claim_dedicated_session(frame: DevorgFrame, server: str | None) -> list[str]:
    """Give an unmarked ``devorg`` session on dev-org's own server its session mark; return diagnostics.

    ``server`` is the server ``frame`` is bound to. On any server but
    ``devorg-tmux``, for a session already marked, and for one holding no
    marked window, this changes nothing.
    """
    if server != DEVORG_TMUX_SERVER or not frame.devorg_session_present():
        return []
    if frame.devorg_owned() or not _holds_marked_window(frame):
        return []
    code, out = frame.run(["tmux", "set-option", "-t", session_option_target(), "@devorg", OWNED_MARK])
    if code != 0:
        return [f"{DEVORG}: cannot mark the session owned: {out.strip()}"]
    return []


def _holds_marked_window(frame: DevorgFrame) -> bool:
    """Whether any window of the ``devorg`` session carries dev-org's window mark."""
    code, out = frame.run(["tmux", "list-windows", "-t", f"={DEVORG}", "-F", "#{@devorg}"])
    if code != 0:
        return False
    return any(line.strip() == OWNED_MARK for line in out.splitlines())
