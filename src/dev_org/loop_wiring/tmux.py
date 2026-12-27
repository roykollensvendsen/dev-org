"""The loop's tmux tick (TMUX-R23, issue #2035).

This module keeps the one ``devorg`` session in order while the loop runs. What
a window shows, and how a starting delivery gets its own, is in
``dev_org.tmux_view``, which the service uses without this folder (issue #4488).
"""

from __future__ import annotations

import os
import sys

from dev_org import tmux_view
from dev_org.core.tmux import TmuxSessions


def _tmux_server_up() -> bool:
    """Whether a tmux server is up, without ever starting one (TMUX-R23).

    tmux starts a server for almost any command it is given, so the loop's
    reconcile must not call tmux when none is running. ``TMUX`` in the
    environment means this very process runs inside one; otherwise the default
    socket file at least exists. This never runs ``tmux`` itself, so it cannot
    start a server by accident.
    """
    if os.environ.get("TMUX"):
        return True
    tmp = os.environ.get("TMUX_TMPDIR") or os.environ.get("TMPDIR") or "/tmp"  # noqa: S108 - tmux's socket dir
    try:
        # tmux's default socket in a socket dir is the file named `default`;
        # a `-L`/`-S` name is started only by a command allowed to. With no
        # `default` socket there is no server, and scanning never starts one.
        return any(entry.name == "default" for entry in os.scandir(tmp))
    except OSError:
        return False


def _tmux_tick() -> None:
    """Put the one ``devorg`` session in order while the loop runs (TMUX-R23).

    Asks which issues have a live attempt and so keep a delivery window, and
    reconciles the one ``devorg`` session — opening what is missing and
    closing every window whose delivery has ended. It never starts a tmux
    server itself (TMUX-R1, TMUX-R23): when none is up it leaves the session
    alone, and a tmux refusal is a diagnostic, never an error.

    TMUX-R32 — the loop lays out tmux only when the operator has asked. It
    therefore also does nothing while the one ``devorg`` session is not open
    and dev-org's own (``operator_asked()`` is False): the session the loop
    would keep in order comes into existence only via ``dev-org attach`` or
    ``dev-org tmux --apply``. Once the operator closes that session, the tick
    lays out nothing again.
    """
    if not _tmux_server_up():
        return
    service_bound = TmuxSessions(
        window_commands={
            "status": tmux_view.overview_view_command(),
            "loop": tmux_view.log_window_command(),
        }
    )
    if not service_bound.operator_asked():
        return
    issues = _tmux_tick_issues()
    _windows, diagnostics = service_bound.reconcile(issues)
    for diagnostic in diagnostics:
        print(f"dev-org tmux: {diagnostic}", file=sys.stderr)  # noqa: T201
    del _windows


def _tmux_tick_issues() -> list[int]:
    """The issues that should carry a ``devorg`` delivery window right now.

    Only an issue with a live attempt keeps one (issue #5119): a live claim or
    a session still running. A delivery that ended any other way than
    ``cleanup.done`` (a closed partial pull request, a refusal, a restart)
    used to keep its window for good.
    """
    return tmux_view.live_window_issues()
