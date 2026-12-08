"""The ``attach`` command: go to dev-org's tmux session, or to one delivery.

TMUX-R21 — ``dev-org attach [<issue>]`` first puts the ``devorg`` session in
order (creates what is missing and starts dead views), then moves the operator
there: inside tmux it switches the calling client, outside it attaches. With an
issue it shows that issue's window, opening one when none exists. No other
client is ever moved.

Its exit codes are the four of CLI-R6 with the meanings TMUX-R21 fixes:
0 attached or switched, 1 the issue is not on the board or there is no terminal
to attach, 2 the argument is not an issue number, 3 tmux is not installed or is
older than 3.2, 4 a session named ``devorg`` exists but dev-org did not make it
(TMUX-R25). A delivery never runs through this command, so a refusal here
stops nobody.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from dev_org import cli_shell, service
from dev_org.core.tmux_sessions import DEVORG, TmuxSessions

if TYPE_CHECKING:
    import argparse

#: The sentinel for "no issue given": ``dev-org attach`` with no argument.
_NO_ISSUE = 0


def attach(args: argparse.Namespace) -> int:
    """Put the ``devorg`` session in order, then switch or attach (TMUX-R21)."""
    issue = _NO_ISSUE
    typed = getattr(args, "issue", None)
    if typed:
        issue = cli_shell.issue_arg(typed, command="attach")

    records = service.log_records()
    result = TmuxSessions().attach(records, issue or None, read_at=datetime.now())

    if result.mode in {"missing", "old"}:
        raise cli_shell.unreachable(
            "tmux is not installed on this machine" if result.mode == "missing" else (
                "tmux is too old for the views in this session"
            ),
            why=result.diagnostics[0] if result.diagnostics else "dev-org draws its views in tmux 3.2 or newer",
            next_step="dev-org status",
        )
    if result.mode == "operators":
        raise cli_shell.not_allowed(
            f"a tmux session named {DEVORG} exists, and dev-org did not make it",
            why="dev-org changes only what carries its mark @devorg",
            next_step=f"tmux rename-session -t '={DEVORG}' mine",
        )
    if result.mode == "no_server":
        raise cli_shell.unreachable(
            "no tmux server is running to attach to",
            why="dev-org does not start a tmux server by itself",
            next_step="dev-org start, or start tmux first",
        )
    if result.mode in {"switched", "attached"}:
        if issue:
            cli_shell.result(f"dev-org attach: now in the {DEVORG} session, on issue {issue}.")
        else:
            cli_shell.result(f"dev-org attach: now in the {DEVORG} session.")
        return int(cli_shell.Exit.OK)
    # failed: the underlying switch/attach refused. Report it the same way, never
    # an uncaught error (TMUX-R30).
    raise cli_shell.failed("could not move into the dev-org tmux session", why="; ".join(result.diagnostics))
