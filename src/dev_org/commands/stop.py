"""The ``stop`` command: stop the loop, or one running attempt with an issue."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import cli_shell
from dev_org.commands import stop_continuation, stop_issue_wiring
from dev_org.loop_control import stop_loop

if TYPE_CHECKING:
    import argparse


def stop(args: argparse.Namespace) -> int:
    """Stop the loop, or one issue's running attempt when an issue is named.

    ``dev-org stop`` (CLI-R26) takes the loop to ``stopped`` and reports the
    state that now holds: it returns at once, and from the moment it is asked
    nothing new starts and nothing merges, while an attempt already running
    runs on to its own end. Asking for the stopped state when it already holds
    changes nothing and exits 0.

    ``dev-org stop <issue>`` (CLI-R37) ends that issue's running attempt now.
    The work so far stays on its branch and in its working copy; the issue
    then needs the operator, of the kind ``stopped``, and the loop picks it
    again only after ``dev-org deliver <issue>``. It exits 0 when an attempt
    was ended, and 1 with ``wrong_state`` when the issue has no running
    attempt.
    """
    raw = getattr(args, "issue", None) or ""
    if not str(raw).strip():
        return stop_loop(args)
    number = cli_shell.issue_arg(str(raw).strip(), command="stop")
    # A hand-back continuation is running work too (issue #1377).
    stop_continuation.record_running_continuation(number)
    return stop_issue_wiring.stop_issue(args, number=number)
