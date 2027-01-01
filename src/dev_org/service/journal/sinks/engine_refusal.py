"""The log line of a command refused inside an engine session (DEL-R23, LOG-R28, issue #6000).

An engine session carries its attempt mark, ``<issue>.<attempt>``, and a steer
or decide command it runs is refused with exit 4. The refusal leaves one
``refused`` line in the log store, carrying the ``why:`` and ``next:`` lines
the command printed, so the operator finds it in ``dev-org log`` afterwards.
It is not written to the follow trace: the trace's refusals are the loop's
picks, which ``status`` counts (CLI-R46).

``dev-org deliver``'s own board checks refuse by the same road (issue #6235):
the refusal is printed and logged, never put in the trace.
"""

from __future__ import annotations

import re

from dev_org.core.observe.log.log import LogError, make_record
from dev_org.service.journal.sinks.record_builders import LOGGED_PROJECT, refusal_detail
from dev_org.service.journal.sinks.records import log_store

#: The reason code and its words on the log page: the operator runs it instead.
REASON = "needs_operator"
REASON_WORDS = "it waits for the operator"

#: The reason code of an issue ``deliver``'s board checks refused (DEL-R33).
NOT_READY = "not_ready"


def issue_of_mark(mark: str) -> int | None:
    """The issue an attempt mark names, or None when the mark names none."""
    match = re.match(r"^(\d+)(?:\.|$)", mark.strip())
    return int(match[1]) if match else None


def journal_engine_refusal(mark: str, *, why: str, next_step: str | None) -> None:
    """Write the one ``refused`` line of an engine's refused command; never fail the command."""
    _append(issue_of_mark(mark), REASON, REASON_WORDS, refusal_detail(why, next_step))


def journal_deliver_refusal(
    issue: int, *, error: str, why: str, next_step: str | None, reason: str = NOT_READY
) -> None:
    """Write the ``refused`` line of an issue ``deliver`` refused before it started; never fail it.

    The line's text is the ``error:`` line ``deliver`` printed, and its detail
    the same ``why:`` and ``next:`` words (LOG-R28). The caller names the
    reason code when it is not ``not_ready``, such as ``untrusted_text``.
    """
    _append(issue, reason, error, refusal_detail(why, next_step))


def _append(issue: int | None, reason: str, text: str, detail: dict[str, str]) -> None:
    record = make_record(
        "delivery.refused",
        LOGGED_PROJECT,
        {"reason": reason, "detail": detail},
        issue=issue,
        text=text,
    )
    try:
        log_store().append(record)
    except LogError, OSError:
        return
