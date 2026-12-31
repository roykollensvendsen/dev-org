"""The log line of a command refused inside an engine session (DEL-R23, LOG-R28, issue #6000).

An engine session carries its attempt mark, ``<issue>.<attempt>``, and a steer
or decide command it runs is refused with exit 4. The refusal leaves one
``refused`` line in the log store, carrying the ``why:`` and ``next:`` lines
the command printed, so the operator finds it in ``dev-org log`` afterwards.
It is not written to the follow trace: the trace's refusals are the loop's
picks, which ``status`` counts (CLI-R46).
"""

from __future__ import annotations

import re

from dev_org.core.log import LogError, make_record
from dev_org.sinks.record_builders import LOGGED_PROJECT
from dev_org.sinks.records import log_store

#: The reason code and its words on the log page: the operator runs it instead.
REASON = "needs_operator"
REASON_WORDS = "it waits for the operator"


def issue_of_mark(mark: str) -> int | None:
    """The issue an attempt mark names, or None when the mark names none."""
    match = re.match(r"^(\d+)(?:\.|$)", mark.strip())
    return int(match[1]) if match else None


def journal_engine_refusal(mark: str, *, why: str, next_step: str) -> None:
    """Write the one ``refused`` line of an engine's refused command; never fail the command."""
    record = make_record(
        "delivery.refused",
        LOGGED_PROJECT,
        {"reason": REASON, "detail": {"why": why, "next": next_step}},
        issue=issue_of_mark(mark),
        text=REASON_WORDS,
    )
    try:
        log_store().append(record)
    except LogError, OSError:
        return
