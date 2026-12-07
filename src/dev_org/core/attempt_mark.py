"""The engine attempt mark: an engine session is never the operator (DEL-R23).

Every engine session dev-org starts carries ``DEVORG_ATTEMPT=<issue>.<attempt>``
in its environment. The mark is the session's own identity, not a credential:
it proves that the process asking for a privileged action is an engine at
work, so ``steer``, ``approve`` and ``merge`` can refuse it with exit code 4.
An engine must never merge, approve, or change who may merge; only the
operator may.

This module is the one place the mark's name, shape, and refusal live, so the
adapter that sets it and the commands that check it can never disagree.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The environment variable every engine session starts with (DEL-R23).
ATTEMPT_ENV = "DEVORG_ATTEMPT"

#: Commands that decide or steer, which an engine session may never run.
#: ``say`` is the operator's words into a running session (DEL-R44): an
#: engine carrying the attempt mark may not send them, or its words would
#: count as the operator's (DEL-R23).
DECIDING_COMMANDS = frozenset({"steer", "approve", "merge", "decide", "say"})

#: The exit code of a refused steer or decide command (DEL-R23).
REFUSAL_EXIT = 4


def mark_for(*, issue: str, attempt: str) -> str:
    """The mark one engine session carries: ``<issue>.<attempt>``.

    ``issue`` is the issue's external id as the board knows it, and
    ``attempt`` is the attempt's own run identity, so two attempts of one
    issue never share a mark.
    """
    return f"{issue}.{attempt}"


def carried_mark(env: Mapping[str, str] | None = None) -> str | None:
    """The attempt mark this process carries, or None for the operator's own.

    An empty or blank value is no mark: a variable set to nothing must never
    read as an engine session, and an absent one is the operator.
    """
    source = os.environ if env is None else env
    value = str(source.get(ATTEMPT_ENV, "") or "").strip()
    return value or None


def refusal(command: str, env: Mapping[str, str] | None = None) -> str | None:
    """Why ``command`` is refused in this process, or None when it may run.

    Only the deciding commands are refused, and only when the process carries
    an engine's mark. The reason names the mark so the log says which attempt
    tried, without pretending the operator asked.
    """
    mark = carried_mark(env)
    if mark is None or command not in DECIDING_COMMANDS:
        return None
    return (
        f"denied: this is engine session {mark}; an engine never {command}s, "
        "merges or approves. The operator does that from the hub."
    )


__all__ = [
    "ATTEMPT_ENV",
    "DECIDING_COMMANDS",
    "REFUSAL_EXIT",
    "carried_mark",
    "mark_for",
    "refusal",
]
