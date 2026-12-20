"""The shape a scenario run reads one issue through (issue #2159).

``CaseObservation`` is what happened to one issue so far, and ``CaseWatch``
is where a run reads it. They live in the gateway so the ``gh`` case watch
can offer them without reaching up into the core; the core's scenario run
imports them from here (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

#: The actual outcome a case has while it has not reached an end.
PENDING = "pending"


@dataclass(frozen=True)
class CaseObservation:
    """What one issue went through, with the time of each step in seconds."""

    outcome: str = PENDING
    picked: float | None = None
    pr_opened: float | None = None
    ci_green: float | None = None
    merged: float | None = None


class CaseWatch(Protocol):
    """Where a run reads what happened to one issue."""

    def observe(self, number: str) -> CaseObservation:
        """The issue's outcome so far and the times of its steps."""
        ...
