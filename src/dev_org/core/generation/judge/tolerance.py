"""The tolerance: how much worse still counts as at least as good (GEN-R26).

For the task set the tolerance is one delivery in ten, rounded up: 3 of 21
fewer ended as expected (GEN-R26). It is counted from the best result on
record for the task set, by any earlier generation, so small falls cannot
add up. Cost and time are reported only: they never accept or refuse a
candidate, and a cost is what the engine reported, marked `(claimed)`, or
`unknown`, never estimated (GEN-R27). The builder test has its own,
separate tolerance (a material 1 of 5 with a floor of 3 of 5, GEN-R28);
that one lives with the builder test, in :mod:`dev_org.core.generation.build.builder_test`.

This module is the tolerance rule and nothing else -- the numbers in, the
comparisons and verdicts out. It does no file IO and keeps no state. The
scorecard (:mod:`dev_org.core.generation.judge.scorecard`) is its caller, feeding the tiers
and collecting the verdicts; this module never writes a record.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

#: The task set is three passes of seven issues: 21 deliveries (GEN-R22).
TASK_SET_TOTAL = 21

#: GEN-R26: the tolerance is one delivery in ten, rounded up. 21 deliveries
#: leave a tolerance of 3, so 3 of 21 fewer ended as expected.
TASK_TOLERANCE = 3

#: GEN-R22: the parent's passes come before the build and stand in its
#: scorecard; the tolerance counts from the best result on record. Cost and
#: time are reported only.
ROW_VERDICTS = ("kept", "worse")


def rounded_up_one_in_ten(amount: int) -> int:
    """One delivery in ten, rounded up (GEN-R26).

    ``amount`` is how many could end as expected. A tenth of it rounds up,
    never down: a tolerance of zero or one must not come from losing the
    decimal of a result like 21, which would leave the "3 of 21" of GEN-R26
    at 2.
    """
    quotient, remainder = divmod(amount, 10)
    return quotient + (1 if remainder else 0)


def task_set_tolerance() -> int:
    """The task set's tolerance: 3 of 21 ended as expected (GEN-R26)."""
    return rounded_up_one_in_ten(TASK_SET_TOTAL)


def best_on_record(totals: Sequence[int | None]) -> int:
    """The best result on record for the task set (GEN-R26).

    The tolerance counts from the best result on record, by any earlier
    generation, so small falls cannot add up. Unreadable results (``None``)
    never stand in the way of that best: an empty record is 0, and a ``None``
    is skipped, because unknown is never a pass and never a measured win.
    """
    best = 0
    for total in totals:
        if total is not None and total > best:
            best = total
    return best


def within_tolerance(parent_best: int, candidate: int, *, tolerance: int = TASK_TOLERANCE) -> bool:
    """Whether the candidate stays within the tolerance of the parent's best.

    ``parent_best`` is the best result on record (GEN-R26). The candidate is
    within tolerance when it fell no further than ``tolerance`` below it, so
    3 of 21 fewer still counts as at least as good and 4 does not.
    """
    return candidate >= parent_best - tolerance


@dataclass(frozen=True)
class CostReport:
    """What the engine said a cost was, reported but never deciding (GEN-R27).

    Cost and time are reported only; they never accept or refuse a candidate.
    A cost is what the engine reported -- a claimed figure -- or unknown; it
    is never estimated. The word ``claimed`` is the record's own marker, so
    an owner reading a record can tell a reported figure from a guess.
    """

    claimed_value: object = None
    is_claimed: bool = False

    @classmethod
    def claimed(cls, value: object) -> CostReport:
        """The engine reported a cost figure; it is marked claimed."""
        return cls(claimed_value=value, is_claimed=True)

    @classmethod
    def unknown(cls) -> CostReport:
        """No cost was reported; it stands as unknown, never zero."""
        return cls(claimed_value=None, is_claimed=False)

    @property
    def word(self) -> str:
        """The record's word: the claimed value, or ``unknown``."""
        if not self.is_claimed or self.claimed_value is None:
            return "unknown"
        return f"{self.claimed_value} (claimed)"


def report_cost(cost: object | None) -> CostReport:
    """Present a cost as the engine reported it, or as unknown (GEN-R27).

    ``None`` (nothing was read) is unknown, never zero and never estimated.
    Anything else is the engine's claimed value, marked ``(claimed)``. There
    is no path here that turns a missing figure into a number.
    """
    if cost is None:
        return CostReport.unknown()
    return CostReport.claimed(cost)


__all__ = [
    "TASK_SET_TOTAL",
    "TASK_TOLERANCE",
    "CostReport",
    "best_on_record",
    "report_cost",
    "rounded_up_one_in_ten",
    "task_set_tolerance",
    "within_tolerance",
]
