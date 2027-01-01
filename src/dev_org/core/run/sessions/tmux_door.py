"""The one door the tmux and attach commands reach dev-org's tmux through (issue #4043, epic #3322).

``dev-org tmux`` and ``dev-org attach`` open dev-org's tmux windows. They read
the tmux part of the core only through the names this door offers, so that
part can move its pieces without reaching into the commands. The door holds
no logic of its own and starts or stops no tmux server: each name is the tmux
part's own object, handed on unchanged.
"""

from __future__ import annotations

from dev_org.core.run.sessions.tmux import DEVORG, TmuxSessions, tmux_available
from dev_org.core.run.sessions.tmux.names import session_target, window_target

__all__ = ["DEVORG", "TmuxSessions", "session_target", "tmux_available", "window_target"]
