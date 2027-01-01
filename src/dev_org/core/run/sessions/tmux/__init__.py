"""Starting, finding and closing dev-org's tmux sessions (issue #2142, ADR-DEV-036).

- ``names``: the session, server and mark names every part shares.
- ``version``: whether the installed tmux is there and new enough.
- ``missing``: saying once that tmux is missing, and again only after it came back.
- ``frame``: the one ``devorg`` session with its fixed and delivery windows.
- ``own``: marking a window dev-org made, and reading a window's own mark.
- ``claim``: claiming an unmarked ``devorg`` session on dev-org's own server.
- ``live``: which issues keep a delivery window, those with a live attempt.
- ``status_line``: the bottom line of the ``devorg`` session, what needs the operator.
- ``lead_window``: the ``lead`` window while a lead session is recorded.
- ``sessions``: ``TmuxSessions``, which runs every tmux command dev-org makes.

Callers import from ``dev_org.core.run.sessions.tmux``; this file re-exports the names
they used from the old single module. Read ``AGENTS.md`` here before a change:
a wrong one can kill the operator's shared tmux server.
"""

from __future__ import annotations

from dev_org.core.run.sessions.tmux.missing import MISSING, TMUX_MISSING, MissingTmux
from dev_org.core.run.sessions.tmux.names import DEVORG, DEVORG_TMUX_SERVER, OWNED_MARK, TmuxResult
from dev_org.core.run.sessions.tmux.sessions import TmuxSessions
from dev_org.core.run.sessions.tmux.version import tmux_available, tmux_meets_requirements, tmux_version

__all__ = [
    "DEVORG",
    "DEVORG_TMUX_SERVER",
    "MISSING",
    "OWNED_MARK",
    "TMUX_MISSING",
    "MissingTmux",
    "TmuxResult",
    "TmuxSessions",
    "tmux_available",
    "tmux_meets_requirements",
    "tmux_version",
]
