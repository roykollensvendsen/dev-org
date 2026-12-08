"""The held-out part of the suite: kept off the hub, run after the last slice.

GEN-R19: a part of the suite is held out — the built examples played on a
second project with other names, numbers and times, kept as OD-GEN-4 says. It
stays off the hub while the build runs. The parent copies it to the hub after
the last slice merged, runs it before the task-set passes, and then removes
it. The scorecard's ``held-out examples`` row says how many passed, never
which (GEN-E5, GEN-E15).

The held-out part is what keeps a candidate from passing by copying the
examples: the builder is not given it while it works, so a program that only
replays what it saw has nothing to replay when the part runs. This module
owns the part's lifecycle and its counted row. It knows no project, no suite
and no runner — the caller says where the part lives on the hub and what the
run reported.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence


class HeldOutState(StrEnum):
    """Where the held-out part is in its life of GEN-R19."""

    #: Kept on the machine the hub's user cannot read, off the hub (OD-GEN-4).
    HELD = "held"
    #: Copied to the hub by the parent after the last slice merged.
    BROUGHT_IN = "brought_in"
    #: Run before the task-set passes.
    RUN = "run"
    #: Removed from the hub, back to the machine the hub's user cannot read.
    REMOVED = "removed"


@dataclass(frozen=True)
class HeldOutResult:
    """The counted row of the held-out part: how many passed, never which.

    GEN-R19: its row says how many passed, never which. ``passed`` and
    ``total`` are the pair the scorecard's ``held-out examples`` row holds
    (GEN-E5); no example is named, so the builder cannot learn from the count
    what it was missing. A pass cut short is ``void`` and is delivered again
    (GEN-R29), so this carries no example names by construction.
    """

    passed: int
    total: int

    def pair(self) -> list[int]:
        """The row's ``[passed, total]`` pair, as the scorecard holds it."""
        return [self.passed, self.total]

    def kept(self) -> bool:
        """Whether every held-out example passed: the row's verdict for the tier."""
        return self.total > 0 and self.passed == self.total


def valid_sequence(states: Sequence[str]) -> bool:
    """Whether a part's states follow the life of GEN-R19.

    The part is held off the hub while the build runs, copied to the hub after
    the last slice merged (``brought_in``), run before the task-set passes
    (``run``), and then removed (``removed``). Each state must be exactly the
    one the spec fixes after the last: a skip, a repeat or a step backwards is
    a fault this guard stops. A state that is not one of the four, or an
    already-removed part, is invalid, never raised — this function only judges.
    """
    order = [one.value for one in HeldOutState]
    previous = -1
    for state in states:
        try:
            index = order.index(state)
        except ValueError:
            return False
        if previous >= 0 and index != previous + 1:
            return False
        previous = index
    return True


def next_state(state: str) -> str:
    """The state that follows ``state`` in the life of GEN-R19.

    Raised when the part is already removed, the end of its life; any other
    unknown state is refused so a caller cannot invent a new ordering.
    """
    order = list(HeldOutState)
    names = [one.value for one in order]
    try:
        index = names.index(state)
    except ValueError:
        message = f"{state!r} is not a state of the held-out part"
        raise ValueError(message) from None
    if index == len(order) - 1:
        message = f"the held-out part is already {state!r}; it has no next state"
        raise ValueError(message)
    return order[index + 1].value
