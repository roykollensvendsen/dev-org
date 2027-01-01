"""The owner's decisions about an issue that waits in the inbox (epic #4283).

An issue somebody opens without being the owner or dev-org waits in the
inbox: the board read marks it and the selection skips it with the reason
``waits for the owner in the inbox`` (``dev_org.model.board.board_holds``, issue
#4453). The owner accepts it with the ``accepted`` label, and then it is
eligible like any other; one the owner turns down never gets the label, so
it is never picked. This module journals each such decision as one record
naming the issue, who decided and when.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.observe.log.log import make_record

if TYPE_CHECKING:
    from dev_org.core.observe.log.log import FileLogStore, LogRecord

#: The owner accepted an outside issue.
ACCEPTED = "accepted"
#: The owner turned an outside issue down.
TURNED_DOWN = "turned_down"

#: The decisions an owner may make about an outside issue.
DECISIONS = frozenset({ACCEPTED, TURNED_DOWN})

#: The words each decision reads as on the log line.
_DECISION_WORDS = {ACCEPTED: "accepted", TURNED_DOWN: "turned down"}


def decide(
    store: FileLogStore,
    *,
    project: str,
    issue: int,
    decision: str,
    decided_by: str,
) -> LogRecord:
    """Journal one change of an issue's inbox state, naming who decided and when.

    ``decision`` is ``accepted`` or ``turned_down``; ``decided_by`` names who
    decided (the owner). ``occurred_at`` is when the decision was made, so the
    journal holds the issue, who decided and when in one record.
    """
    if decision not in DECISIONS:
        message = f"an inbox decision is accepted or turned_down, not {decision!r}"
        raise ValueError(message)
    record = make_record(
        "inbox.decided",
        project,
        {"decision": decision, "decided_by": decided_by},
        issue=issue,
        text=f"{_DECISION_WORDS[decision]}, by {decided_by}",
    )
    return store.append(record)


__all__ = ["ACCEPTED", "DECISIONS", "TURNED_DOWN", "decide"]
