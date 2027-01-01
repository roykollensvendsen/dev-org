"""Whether an attempt's engine finished inside its own time (issue #4642).

An attempt's whole length also holds dev-org's own checks and reviews, so a
long attempt need not be one whose engine ran out of time. The trace says
which it was: ``delivery.checks_time_reserved`` names the time the engine got
as it starts, and the ``session.usage`` of phase ``work`` marks when it ended.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.ends import moment_of, payload_of

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from datetime import datetime

#: An engine that used at least this share of its time ran out of it.
LATE_SHARE = 0.9


def finished_in_time(records: Iterable[Mapping[str, object]]) -> frozenset[str]:
    """The attempts whose engine ended well inside the time it was given.

    An attempt whose trace lacks either record is left out: nothing shows that
    its engine finished in time, so its whole length still judges it.
    """
    given: dict[str, tuple[datetime, int]] = {}
    ended: dict[str, datetime] = {}
    for record in records:
        attempt, at = str(record.get("attempt_id") or ""), moment_of(record)
        if not attempt or at is None:
            continue
        budget = _time_given(record)
        if budget:
            given[attempt] = (at, budget)
        elif _work_ended(record):
            ended[attempt] = at
    return frozenset(
        attempt
        for attempt, (start, budget) in given.items()
        if attempt in ended and (ended[attempt] - start).total_seconds() < budget * LATE_SHARE
    )


def _time_given(record: Mapping[str, object]) -> int:
    """The seconds the engine got, when this record names them; otherwise 0."""
    if record.get("event_type") != "delivery.checks_time_reserved":
        return 0
    budget = payload_of(record).get("engine_budget_s")
    return budget if isinstance(budget, int) else 0


def _work_ended(record: Mapping[str, object]) -> bool:
    """Whether this record marks the end of the engine's work session."""
    return record.get("event_type") == "session.usage" and payload_of(record).get("phase") == "work"


__all__ = ["LATE_SHARE", "finished_in_time"]
