"""The loop's tmux tick (TMUX-R23, issue #2035).

Between its passes the loop puts the one ``devorg`` session in order: it opens
the windows of running deliveries and closes those that were cleaned up. The
sessions and the pane commands themselves are in ``dev_org.tmux_view``, which
the service uses without this folder (issue #4488).
"""

from __future__ import annotations

import os
import shlex
import sys

from dev_org import tmux_view
from dev_org.core.tmux import TmuxSessions
from dev_org.sinks.records import log_store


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

    Reads the follow trace, decides which issues should have a delivery window
    (from their first ``delivery.started`` up to their ``cleanup.done``), and
    reconciles the one ``devorg`` session — opening what is missing and
    closing windows whose deliveries were cleaned up. It never starts a tmux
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

    Each issue keeps a window from its first ``delivery.started`` until its
    ``cleanup.done`` (TMUX-R3, TMUX-R22), whatever else happened to it; a
    window the operator closed comes back only because the issue is still in
    this list (its state changed), never without a reason.
    """
    store = log_store()
    try:
        records = store.read_all()
    except OSError, ValueError, RuntimeError:
        return []
    started: set[int] = set()
    cleaned: set[int] = set()
    for record in records:
        issue = record.issue
        if issue is None:
            continue
        if record.event_type == "delivery.started":
            started.add(issue)
        elif record.event_type == "cleanup.done":
            cleaned.add(issue)
    return sorted(issue for issue in started if issue not in cleaned)


def _transcript_command(issue: int) -> str:
    """A delivery window's transcript pane: the session, redrawn in place.

    The right pane of a delivery window at 120 columns or more shows what the
    engine told it (TMUX-E8): ``dev-org session --task t-GH-<issue>``, drawn
    again every 5 seconds so the transcript stays current. The window names
    the issue by number, and its task is ``t-GH-<issue>`` by the loop's own
    naming (the drill-in task id, as ``_issue_number`` reads it back).
    """
    loop = f"while true; do clear; dev-org session --task t-GH-{issue} 2>/dev/null; sleep 5; done"
    return f"sh -c {shlex.quote(loop)}"
