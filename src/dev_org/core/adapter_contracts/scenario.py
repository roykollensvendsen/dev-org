"""The shape a scenario run reads one issue through (issue #2159).

``CaseObservation`` is what happened to one issue so far, and ``CaseWatch``
is where a run reads it. The core defines them (ADR-DEV-043, issue #3325):
the core's scenario run asks for them, and the ``gh`` case watch in the
gateway fits them. This folder ranks with the core's common part, so the
gateway imports it without reaching up into the rest of the core.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

#: The actual outcome a case has while it has not reached an end.
PENDING = "pending"


@dataclass(frozen=True)
class CaseObservation:
    """What one issue went through, with the time of each step in seconds.

    ``comments`` are the issue's comment bodies, oldest first, and
    ``attempts_ended`` counts the attempts on it that have ended. A watch
    reports them as it read them; the scenario run decides what they mean.
    """

    outcome: str = PENDING
    picked: float | None = None
    pr_opened: float | None = None
    ci_green: float | None = None
    merged: float | None = None
    comments: tuple[str, ...] = ()
    attempts_ended: int = 0


class CaseWatch(Protocol):
    """Where a run reads what happened to one issue."""

    def observe(self, number: str) -> CaseObservation:
        """The issue's outcome so far and the times of its steps."""
        ...
