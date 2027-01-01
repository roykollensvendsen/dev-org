"""The loop's tmux tick (TMUX-R23, issue #2035).

This module keeps the one ``devorg`` session in order while the loop runs. What
a window shows, and how a starting delivery gets its own, is in
``dev_org.service.loop.tmux_view``, which the service uses without this folder (issue #4488).
"""

from __future__ import annotations

import os
import pathlib
import stat
import sys

from dev_org.core.run.sessions import tmux
from dev_org.core.run.sessions.lead_session import LeadService, LeadStore
from dev_org.core.run.sessions.tmux import TmuxSessions
from dev_org.core.run.sessions.tmux.claim import claim_dedicated_session
from dev_org.core.run.sessions.tmux.names import DEVORG_TMUX_SERVER
from dev_org.foundation.state import forms
from dev_org.service.journal.sinks import loop_journal
from dev_org.service.loop import tmux_view


def _tmux_server_up() -> bool:
    """Whether dev-org's own tmux server is up, without ever starting one (TMUX-R23).

    tmux starts a server for almost any command it is given, so the loop's
    reconcile must not call tmux when none is running. dev-org's views live on
    their own server, ``tmux -L devorg-tmux`` (t-GH-688), whose socket is the
    file ``devorg-tmux`` in tmux's per-user socket folder
    ``<TMUX_TMPDIR or /tmp>/tmux-<uid>/``. The check looks for that socket.
    It used to look for a file named ``default`` straight in ``/tmp``, which
    never exists, so the tick never ran and finished deliveries' windows were
    never closed (issue #5119). This never runs ``tmux`` itself, so it cannot
    start a server by accident.
    """
    tmp = os.environ.get("TMUX_TMPDIR") or "/tmp"  # noqa: S108 - tmux's socket dir
    socket = pathlib.Path(tmp) / f"tmux-{os.getuid()}" / DEVORG_TMUX_SERVER
    try:
        return stat.S_ISSOCK(socket.stat().st_mode)
    except OSError:
        return False


def _tmux_there() -> bool:
    """Whether a usable tmux is installed; a new absence is logged once (TMUX-R30, issue #6337).

    The tick runs every few seconds, so the shared report writes one
    ``tmux.missing`` record for each time tmux goes missing, never one per look.
    """
    return tmux.MISSING.look(present=tmux.tmux_available(), journal=loop_journal.journal_trace_record)


def _tmux_tick() -> None:
    """Put the one ``devorg`` session in order while the loop runs (TMUX-R23).

    Asks which issues have a live attempt and so keep a delivery window, and
    reconciles the one ``devorg`` session — opening what is missing and
    closing every window whose delivery has ended. Then the session's status
    line shows what needs the operator (TMUX-R5). The ``lead`` window is open
    while a lead session is recorded, and closed once it is not (TMUX-R31).
    It never starts a tmux server itself (TMUX-R1, TMUX-R23): when none is up it leaves the session
    alone, and a tmux refusal is a diagnostic, never an error.

    TMUX-R32 — the loop lays out tmux only when the operator has asked. It
    therefore also does nothing while the one ``devorg`` session is not open
    and dev-org's own (``operator_asked()`` is False): the session the loop
    would keep in order comes into existence only via ``dev-org attach`` or
    ``dev-org tmux --apply``. Once the operator closes that session, the tick
    lays out nothing again.

    The tick talks to dev-org's own server, the same one every delivery
    window is opened on (issue #5155). Built without it, the tick kept the
    ``devorg`` session on the operator's default server in order and never
    saw the 1813 windows left open on dev-org's own.
    """
    if not _tmux_there() or not _tmux_server_up():
        return
    service_bound = TmuxSessions(
        window_commands={
            "status": tmux_view.overview_view_command(),
            "loop": tmux_view.log_window_command(),
            "transcript": tmux_view.transcript_window_command(),
        },
        server=DEVORG_TMUX_SERVER,
    )
    # The dedicated server holds nothing of the operator's, so an unmarked
    # session there with dev-org's windows is dev-org's own (issue #5170).
    diagnostics = claim_dedicated_session(service_bound, DEVORG_TMUX_SERVER)
    if service_bound.operator_asked():
        diagnostics.extend(service_bound.reconcile(_tmux_tick_issues())[1])
        diagnostics.extend(service_bound.order_lead_window(lead_recorded=_lead_recorded()))
        diagnostics.extend(service_bound.show_line_one())
    for diagnostic in diagnostics:
        print(f"dev-org tmux: {diagnostic}", file=sys.stderr)  # noqa: T201


def _lead_recorded() -> bool:
    """Whether the words lane records a lead session now (VOICE-R2), so it keeps its window (TMUX-R31).

    A record that cannot be read counts as none, so the tick never stops on it.
    """
    try:
        return LeadService(store=LeadStore(forms.state_dir())).current() is not None
    except OSError, ValueError:
        return False


def _tmux_tick_issues() -> list[int]:
    """The issues that should carry a ``devorg`` delivery window right now.

    Only an issue with a live attempt keeps one (issue #5119): a live claim or
    a session still running. A delivery that ended any other way than
    ``cleanup.done`` (a closed partial pull request, a refusal, a restart)
    used to keep its window for good.
    """
    return tmux_view.live_window_issues()
