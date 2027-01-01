"""The ``attach`` command: go to dev-org's tmux session, or to one delivery.

``dev-org attach [<issue>]`` first puts the one ``devorg`` session in order
(TMUX-R21): it lays the frame, opens any missing delivery window, and starts
dead views. Inside tmux it switches the *calling* client into the session;
outside it attaches a new one. With an issue it shows that delivery's window,
opening one if none exists. No other client is ever moved (TMUX-R21, TMUX-R1).

Safety first (TMUX-R25, TMUX-R28, TMUX-R30): the command refuses before it
sends a tmux command when tmux is missing or older than 3.2 (exit 3), and it
refuses when a session named ``devorg`` runs without dev-org's ``@devorg``
mark (exit 4); both go on ``dev_org.entries.cli.cli_shell``'s error lines. A delivery runs
unchanged without tmux, and every fact the window shows is also in ``status``,
``show``, ``log`` and ``transcript``.

Exit codes, in the meanings of CLI-R6: 0 attached or switched, 1 the issue is
not on the board or there is no terminal to attach, 2 the argument is not an
issue number, 3 tmux is not installed or is older than 3.2, 4 a session named
``devorg`` exists without ``@devorg``.
"""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING

from dev_org.core.run.sessions.tmux_door import (
    DEVORG,
    TmuxSessions,
    session_target,
    tmux_available,
    window_target,
)
from dev_org.entries.cli import cli_shell
from dev_org.service.loop import tmux_view

if TYPE_CHECKING:
    import argparse


def _in_tmux() -> bool:
    """Whether this process runs inside a tmux client attached to a session.

    tmux sets ``TMUX`` in a pane's environment. ``TMUX_PANE`` alone (set by
    some tmux setups) does not mean an attached client, so dev-org keys on
    ``TMUX`` — the environment tmux itself uses to find its socket.
    """
    return bool(os.environ.get("TMUX"))


def _issue_number(args: argparse.Namespace) -> int | None:
    """The optional issue argument, validated as a number (exit 2 when not)."""
    issue = getattr(args, "issue", None)
    if issue in (None, ""):
        return None
    if not str(issue).isdigit():
        raise cli_shell.usage(
            f"attach needs an issue number, not {str(issue)!r}",
            why="the argument after attach, when present, must be an issue number",
            next_step="dev-org attach --help",
        )
    return int(issue)


def attach(args: argparse.Namespace) -> int:
    """Go to dev-org's tmux session, or to one delivery (TMUX-R21).

    The session is put in order first, then the calling client is switched
    inside (or attached outside). With an issue the delivery window — opened
    when it has none — is shown, and no other client moves. The command
    refuses with exit 3 when tmux is missing or older than 3.2, and with exit
    4 when a session named ``devorg`` exists without dev-org's mark; a missing
    tmux is reported once, never as an error that stops anything (TMUX-R30).
    """
    issue = _issue_number(args)
    if not tmux_available():
        raise cli_shell.unreachable(
            "tmux is not installed on this machine",
            why="dev-org draws its views in tmux 3.2 or newer, and finds none",
            next_step="dev-org status",
        )
    service_bound = TmuxSessions()
    if service_bound.devorg_session_present() and not service_bound.devorg_owned():
        raise cli_shell.not_allowed(
            f"a tmux session named {DEVORG} exists, and dev-org did not make it",
            why="dev-org changes only what carries its mark @devorg",
            next_step=f"tmux rename-session -t '={DEVORG}' mine",
        )
    # Put the session in order: create what is missing, open the delivery
    # window the operator asked for, so the attach below lands on a ready
    # frame. tmux refusals are diagnostics, never an error that stops anything.
    _put_in_order(service_bound, issue)
    return _move(service_bound, issue)


def _put_in_order(service_bound: TmuxSessions, issue: int | None) -> None:
    """Lay the frame and the asked-for delivery window; report what could not be made.

    Every issue with a live attempt keeps its window too, so attaching never
    closes the window of a delivery that is still running (issue #5119).
    """
    issues = tmux_view.live_window_issues()
    if issue is not None and issue not in issues:
        issues.append(issue)
    _windows, diagnostics = service_bound.reconcile(issues)
    for diagnostic in diagnostics:
        print(f"dev-org attach: {diagnostic}", file=sys.stderr)  # noqa: T201
    del _windows


def _move(service_bound: TmuxSessions, issue: int | None) -> int:
    """Switch the calling client into the session (or attach outside) and show the window."""
    # ``start``/``deliver``/``attach`` are the only commands that may start a
    # tmux server (TMUX-R1); ``attach`` consciously attaches to it now.
    # The delivery window is made active first (found by its issue mark, an
    # exact target, TMUX-R26), so the switch or attach that follows lands on it.
    if issue is not None:
        _select_issue_window(service_bound, issue)
    if _in_tmux():
        code, out = service_bound.run(["tmux", "switch-client", "-t", session_target()])
        if code != 0:
            raise cli_shell.failed(
                "could not switch this client into dev-org's session",
                why=out.strip() or "tmux refused the switch",
                next_step="dev-org status",
            )
    else:
        # tmux can attach only from a real terminal; a pipe or a file is "no
        # terminal to attach" (TMUX-R21, exit 1) rather than a guessed failure.
        if not os.isatty(0) or not os.isatty(1):
            raise cli_shell.failed(
                "there is no terminal to attach",
                why="attach needs a terminal tmux can attach",
                next_step="run dev-org attach in a real terminal",
            )
        code, out = service_bound.run(["tmux", "attach-session", "-t", session_target()])
        if code != 0:
            raise cli_shell.failed(
                "could not attach to dev-org's session",
                why=out.strip() or "tmux refused the attach",
                next_step="dev-org status",
            )
    return 0


def _select_issue_window(service_bound: TmuxSessions, issue: int) -> None:
    """Make the delivery window for ``issue`` the session's active window.

    ``select-window`` names the window to show on the next switch/attach. The
    window is found by its ``@devorg_issue`` mark and addressed through the
    exact ``=devorg`` session (TMUX-R26); a window already gone is a true
    nothing — the operator closed it and the reconcile will reopen it on its
    own, so attach never forces a pane that was deliberately closed.
    """
    window_id = service_bound.delivery_window_id(issue)
    if window_id is None:
        return
    service_bound.run(["tmux", "select-window", "-t", window_target(window_id)])


__all__ = ["attach"]
