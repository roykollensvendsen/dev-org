"""The builder test: five slices of the build, named before it starts (GEN-R28).

The builder set is five slices of the build, named before it starts. After
the build, parent and candidate each deliver those five again under the same
conditions, each starting from the slice's starting commit (GEN-R23's
fixture) with nobody playing the operator. Ended as expected means merged
with no step-in (STEP-IN of GEN-R25). The candidate's result is counted from
its parent's, with a tolerance of 1 of 5, and must reach at least 3 of 5
whatever its parent did (GEN-R28).

Unknown is never a pass (GEN-R29): no build starts before the parent's
scorecard has a value in the first two tiers and the builder set is named; a
value that cannot be read for the candidate counts as worse; and a pass cut
short from outside is ``void`` and delivered again, with three voids in a row
stopping the comparison. These rules are what this module turns into a
verdict; it keeps no state, so the caller hands in the numbers it measured.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

#: GEN-R28: the builder set is five slices of the build.
BUILDER_SET_SIZE = 5

#: GEN-R28: the candidate's result is counted from the parent's, with a
#: tolerance of 1 of 5.
BUILDER_TOLERANCE = 1

#: GEN-R28: and must reach at least 3 of 5 whatever its parent did.
BUILDER_FLOOR = 3

#: GEN-R29: three voids in a row stop the comparison and need the owner.
VOIDS_STOP = 3


def name_builder_set(slices: Sequence[object]) -> tuple[object, ...]:
    """GEN-R28: name the builder set -- five slices -- before it starts.

    The five slices of the build are named before the build starts, so both
    the parent and the candidate deliver the same five after it. Anything
    else is not a builder set: it raises, because a set that is not five
    cannot be the thing a candidate is measured against.
    """
    named = tuple(slices)
    if len(named) != BUILDER_SET_SIZE:
        msg = f"the builder set is {BUILDER_SET_SIZE} slices, got {len(named)}"
        raise ValueError(msg)
    return named


def builder_ended(*, merged: bool, step_ins: int = 0) -> bool:
    """GEN-R28: one slice of the builder set ended as expected.

    Ended as expected means merged, with no step-in (GEN-R25's step-in). A
    slice that did not merge, or merged after the operator entered a delivery,
    did not end as expected.
    """
    return merged and step_ins == 0


def builder_verdict(parent_ended: int, candidate_ended: int | None) -> str:
    """GEN-R28: the candidate's verdict on the builder test.

    Counted from the parent with a tolerance of 1 of 5: the candidate stays
    at least as good when it fell no further than one below the parent. It
    must also reach the floor of 3 of 5 whatever the parent did. An unreadable
    candidate counts as worse (GEN-R29), so it never passes.
    """
    if candidate_ended is None:
        return "worse"
    within_tolerance = candidate_ended >= parent_ended - BUILDER_TOLERANCE
    reaches_floor = candidate_ended >= BUILDER_FLOOR
    return "kept" if within_tolerance and reaches_floor else "worse"


@dataclass(frozen=True)
class VoidRun:
    """Consecutive void passes of one builder test (GEN-R29).

    A pass cut short from outside -- the provider refuses, the hub restarts,
    or the log store is lost -- is ``void`` and delivered again. Three voids
    in a row stop the comparison and need the owner. The caller keeps this on
    its deliveries and hands it back after each one; this module only decides
    when a run must stop.
    """

    run: int = 0

    def add(self) -> VoidRun:
        """One more pass was void: extend the run."""
        return VoidRun(self.run + 1)

    @property
    def should_stop(self) -> bool:
        """GEN-R29: whether the run has stopped the comparison."""
        return self.run >= VOIDS_STOP


__all__ = [
    "BUILDER_FLOOR",
    "BUILDER_SET_SIZE",
    "BUILDER_TOLERANCE",
    "VOIDS_STOP",
    "VoidRun",
    "builder_ended",
    "builder_verdict",
    "name_builder_set",
]
