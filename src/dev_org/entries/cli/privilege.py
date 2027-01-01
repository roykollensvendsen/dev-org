"""The mandate gate the privileged commands pass before they act (issue #211, issue #4093).

It sits beside the commands that call it, so a command that only needs the
gate does not import the whole service for it.
"""

from __future__ import annotations

from dev_org.foundation.support.profile import mandate_refusal
from dev_org.service.loop import cli_errors


def gate_privileged(command: str) -> None:
    """Refuse a privileged command outside its mandate; raise when refused.

    The profile mechanism (issue #211): the same program never grants a
    privileged command to a context that lacks the mandate to hold it. A
    session trying ``deliver`` or ``work``, or a node trying the hub's
    durable-log recovery, is refused with the mandate reason naming the command
    and the context, as a "not allowed" answer with exit code 4 (CLI-R6). An
    unverifiable context (no explicit node/session token) is left to the
    command's own store fallback, so the read views the documentation shows
    keep their established degraded output; it is never treated as the hub.
    """
    reason = mandate_refusal(command)
    if reason is not None:
        raise cli_errors.not_allowed(reason, next_step="dev-org --help")
