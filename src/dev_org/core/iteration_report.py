"""Iteration report: the share of deliveries that end ``partial``.

BOARD-R5 keeps three counts for a slice -- a title, two or three
criteria, and one to eight expected files -- and calls the numbers a
first guess. BOARD-R26 is how the guess is judged: after the work, one
number for each iteration, the share of deliveries that end
``partial``, given for issues with two criteria and for those with
three. This module is that counting and nothing else: it takes the
deliveries a caller read off the board and the log -- an iteration is
a milestone named ``Iteration <n>`` (BOARD-R37), the criteria count
comes from the issue's body, and the ending from the delivery -- and
gives the share per bucket. It reads no board and writes nothing:
building a report moves no limit. The limits change only from a
report like this one, judged by a person and then moved in the one
place that enforces them (``MIN_CRITERIA`` and ``MAX_CRITERIA`` in
:mod:`dev_org.core.split`), never by the report itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.split import MAX_CRITERIA, MIN_CRITERIA

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The criteria counts the report gives a share for (BOARD-R26).
REPORTED_CRITERIA_COUNTS = (2, 3)


@dataclass(frozen=True)
class DeliveryOutcome:
    """One delivery as the report counts it: its iteration and its ending.

    ``iteration`` is the milestone name the issue carried, or None when
    it carried none; an issue without one belongs to no iteration's
    report (it is still picked like any other, BOARD-R37).
    ``criteria_count`` is the number of acceptance criteria the issue
    stood with. ``ended_partial`` says the delivery ended ``partial``
    -- it ran out of time and was kept as a draft, not merged away.
    """

    iteration: str | None
    criteria_count: int
    ended_partial: bool

    def __post_init__(self) -> None:
        """Refuse a count no issue can stand with."""
        if self.criteria_count < 1:
            msg = f"criteria_count is {self.criteria_count}, not a count of criteria"
            raise ValueError(msg)


@dataclass(frozen=True)
class CriteriaShare:
    """Deliveries for one criteria count: how many, how many partial, the share."""

    criteria_count: int
    deliveries: int = 0
    partial: int = 0

    @property
    def share(self) -> float | None:
        """The share that ended partial, or None when nothing was delivered."""
        if self.deliveries == 0:
            return None
        return self.partial / self.deliveries

    def render(self) -> str:
        """One line of the report, in BOARD-R26's terms."""
        if self.deliveries == 0:
            return f"{self.criteria_count} criteria: no deliveries."
        noun = "delivery" if self.deliveries == 1 else "deliveries"
        percent = round(100 * self.partial / self.deliveries)
        return (
            f"{self.criteria_count} criteria: {self.partial} of {self.deliveries} "
            f"{noun} ended partial ({percent}%)."
        )


@dataclass(frozen=True)
class IterationReport:
    """One iteration judged: the partial share for two and for three criteria."""

    iteration: str
    shares: tuple[CriteriaShare, ...]

    def share_for(self, criteria_count: int) -> CriteriaShare:
        """The share for one criteria count; an unreported count reads empty."""
        for share in self.shares:
            if share.criteria_count == criteria_count:
                return share
        return CriteriaShare(criteria_count=criteria_count)

    def render(self) -> str:
        """The report as text: one line per bucket, and how the limits move."""
        lines = [f"Iteration report for {self.iteration} (BOARD-R26):"]
        lines.extend(share.render() for share in self.shares)
        lines.append(
            f"The BOARD-R5 limits stand at {MIN_CRITERIA} or {MAX_CRITERIA} criteria; "
            "they change only from a report like this one."
        )
        return "\n".join(lines) + "\n"


def build_iteration_report(outcomes: Iterable[DeliveryOutcome], iteration: str) -> IterationReport:
    """Count one iteration's deliveries by criteria count (BOARD-R26).

    Only outcomes carrying ``iteration`` count, and only the two
    reported counts get a share: a delivery of a larger slice (picked
    with more criteria, as BOARD-R5 allows) stands in neither bucket,
    so the two shares stay what BOARD-R26 asks for and nothing else
    is folded into them.
    """
    counts = {count: [0, 0] for count in REPORTED_CRITERIA_COUNTS}
    for outcome in outcomes:
        if outcome.iteration != iteration or outcome.criteria_count not in counts:
            continue
        bucket = counts[outcome.criteria_count]
        bucket[0] += 1
        bucket[1] += int(outcome.ended_partial)
    shares = tuple(
        CriteriaShare(criteria_count=count, deliveries=total, partial=partial)
        for count, (total, partial) in sorted(counts.items())
    )
    return IterationReport(iteration=iteration, shares=shares)


__all__ = [
    "REPORTED_CRITERIA_COUNTS",
    "CriteriaShare",
    "DeliveryOutcome",
    "IterationReport",
    "build_iteration_report",
]
