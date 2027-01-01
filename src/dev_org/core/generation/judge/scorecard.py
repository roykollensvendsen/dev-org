"""The scorecard: the tiers composed, the verdicts computed (GEN-R26 to GEN-R30).

A candidate is at least as good when it passes the first two tiers and the
builder test, in this order; the first lost ends the comparison, and the
third tier (REPORTED ONLY) is reported and never decides (GEN-R20, GEN-R26,
GEN-R28). The parent writes the scorecard -- a candidate never judges itself
(GEN-R30), and source that no command and no example reaches counts neither
for a candidate nor against it. Unknown is never a pass (GEN-R29).

This module composes the tiers and computes their verdicts from the recorded
or fixture numbers its caller hands in (the tiers' measures are the task-set
and suite slices, already delivered). It writes no record and keeps no
state; :mod:`dev_org.foundation.state.generations` writes the pair, and the verdicts
here are what a record's own numbers carry.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.generation.build.builder_test import (
    BUILDER_FLOOR,
    BUILDER_SET_SIZE,
    BUILDER_TOLERANCE,
    builder_verdict,
    name_builder_set,
)
from dev_org.core.generation.judge.tolerance import (
    TASK_SET_TOTAL,
    TASK_TOLERANCE,
    task_set_tolerance,
    within_tolerance,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

#: The tier names, in the order the comparison walks them (GEN-R20 to GEN-R28).
MUST_NOT_LOSE = "must_not_lose"
MUST_NOT_GET_WORSE = "must_not_get_worse"
BUILDER_TEST = "builder_test"
REPORTED_ONLY = "reported_only"

#: The tiers in the order a candidate is judged: the three that decide.
DECIDING_TIERS: tuple[str, ...] = (MUST_NOT_LOSE, MUST_NOT_GET_WORSE, BUILDER_TEST)


@dataclass(frozen=True)
class ScorecardRow:
    """One row of the scorecard, as a record's twin carries it (GEN-E15).

    A pair is "how many, of how many". ``verdict`` is one of the row verdicts
    the record prints -- ``kept``, ``worse``, ``lost``, or ``null`` for "not
    counted" (an earlier tier refused) and for the REPORTED ONLY rows, which
    decide nothing.
    """

    tier: str
    measure: str
    tolerance: int | None
    parent: list[int] | None
    candidate: list[int] | None
    verdict: str | None
    floor: int | None = None

    def to_dict(self) -> dict[str, object]:
        """The row as the record's twin holds it."""
        row: dict[str, object] = {
            "tier": self.tier,
            "measure": self.measure,
            "tolerance": self.tolerance,
            "parent": self.parent,
            "candidate": self.candidate,
            "verdict": self.verdict,
        }
        if self.floor is not None:
            row["floor"] = self.floor
        return row


@dataclass(frozen=True)
class Scorecard:
    """The composed scorecard: its rows and the candidate's verdict.

    ``verdict`` is the overall one the record carries: ``qualified`` when the
    first two tiers and the builder test are all kept, ``refused`` when one
    of them is lost or worse. A baseline (no parent) compares nothing.
    """

    rows: tuple[ScorecardRow, ...]
    verdict: str

    def twin(self) -> list[dict[str, object]]:
        """The rows as the record's ``scorecard`` field would hold them."""
        return [row.to_dict() for row in self.rows]


def _lost_count(parent: Sequence[int] | None, candidate: Sequence[int] | None) -> int:
    """First-tier loss: how many the parent passes that the candidate does not.

    GEN-R20 judges a must-not-lose example by whether the candidate passes
    every one the parent passes. With only the pair in hand the lost count is
    the difference when the candidate passed fewer -- line up the parent's and
    the candidate's passed counts and count what fell away.
    """
    if parent is None or candidate is None:
        return 0
    return max(0, parent[0] - candidate[0])


def _as_pair(value: Sequence[int] | None) -> list[int] | None:
    """A recorded pair as the row carries it, or ``None`` when unreadable."""
    return list(value) if value is not None else None


def _must_not_lose_built(parent: Sequence[int] | None, candidate: Sequence[int] | None) -> str:
    """The must-not-lose verdict of the built examples (GEN-R20)."""
    return "lost" if _lost_count(parent, candidate) else "kept"


def _must_not_lose_held_out(parent: Sequence[int] | None, candidate: Sequence[int] | None) -> str:
    """The must-not-lose verdict of the held-out examples (GEN-R20)."""
    return "lost" if _lost_count(parent, candidate) else "kept"


def _must_not_get_worse(parent_best: int, candidate: Sequence[int] | None) -> str:
    """GEN-R26: the task-set verdict, within the tolerance of 3 of 21."""
    if candidate is None:
        return "worse"
    candidate_ended = candidate[0]
    return "kept" if within_tolerance(parent_best, candidate_ended, tolerance=TASK_TOLERANCE) else "worse"


@dataclass(frozen=True)
class TierMeasured:
    """The numbers behind one side's rows, as measured or recorded.

    A pair is "how many, of how many". ``None`` means the value was never
    measurable or recorded; unknown is never a pass (GEN-R29). The builder
    set is named before any of this is handed in.
    """

    must_not_lose_built: Sequence[int] | None = None
    must_not_lose_held: Sequence[int] | None = None
    task_set: Sequence[int] | None = None
    builder_ended: int | None = None


def _tier_must_not_lose(
    parent: TierMeasured,
    candidate: TierMeasured,
) -> tuple[list[ScorecardRow], bool]:
    """Tier 1, must not lose: the built and held-out example rows (GEN-R20).

    A lost built example stops the run and leaves the held-out row uncounted,
    and a lost held-out example stops it too. Reports whether the tier refused
    the candidate, so the comparison can stop here in one place.
    """
    built_verdict = _must_not_lose_built(parent.must_not_lose_built, candidate.must_not_lose_built)
    held_verdict = (
        "not counted"
        if built_verdict == "lost"
        else _must_not_lose_held_out(parent.must_not_lose_held, candidate.must_not_lose_held)
    )
    rows = [
        ScorecardRow(
            tier=MUST_NOT_LOSE,
            measure="built_examples",
            tolerance=0,
            parent=_as_pair(parent.must_not_lose_built),
            candidate=_as_pair(candidate.must_not_lose_built),
            verdict=built_verdict,
        ),
        ScorecardRow(
            tier=MUST_NOT_LOSE,
            measure="held_out_examples",
            tolerance=0,
            parent=_as_pair(parent.must_not_lose_held),
            candidate=_as_pair(candidate.must_not_lose_held),
            verdict=None if held_verdict == "not counted" else held_verdict,
        ),
    ]
    refused = built_verdict == "lost" or held_verdict == "lost"
    return rows, refused


def _tier_must_not_get_worse(
    candidate: TierMeasured,
    parent_best_task_set: int,
    *,
    stopped: bool,
) -> tuple[list[ScorecardRow], bool]:
    """Tier 2, must not get worse: the task-set row (GEN-R26).

    Counted only when an earlier tier did not stop the run, and an unreadable
    candidate counts as worse (GEN-R29). Reports whether the tier refused.
    """
    task_verdict = "not counted" if stopped else _must_not_get_worse(parent_best_task_set, candidate.task_set)
    rows = [
        ScorecardRow(
            tier=MUST_NOT_GET_WORSE,
            measure="task_set_as_expected",
            tolerance=task_set_tolerance(),
            parent=[parent_best_task_set, TASK_SET_TOTAL],
            candidate=_as_pair(candidate.task_set),
            verdict=None if task_verdict == "not counted" else task_verdict,
        )
    ]
    refused = task_verdict == "worse"
    return rows, refused


def _tier_builder(
    parent: TierMeasured,
    candidate: TierMeasured,
    *,
    stopped: bool,
) -> tuple[list[ScorecardRow], bool]:
    """Tier 3, the builder test: the builder-set row (GEN-R28).

    With no recorded run on either side there is nothing to judge, so the row
    is simply uncounted. Otherwise a stopped run or a worse builder test
    leaves it uncounted. Reports whether the tier refused.
    """
    parent_builder = parent.builder_ended
    candidate_builder = candidate.builder_ended
    if parent_builder is None and candidate_builder is None:
        builder_outcome = "not counted"
        builder_parent, builder_candidate = None, None
    else:
        builder_outcome = (
            "not counted" if stopped else builder_verdict(parent_builder or 0, candidate_builder)
        )
        builder_parent = [parent_builder or 0, BUILDER_SET_SIZE]
        builder_candidate = [candidate_builder, BUILDER_SET_SIZE] if candidate_builder is not None else None
    rows = [
        ScorecardRow(
            tier=BUILDER_TEST,
            measure="builder_set_as_expected",
            tolerance=BUILDER_TOLERANCE,
            floor=BUILDER_FLOOR,
            parent=builder_parent,
            candidate=builder_candidate,
            verdict=None if builder_outcome == "not counted" else builder_outcome,
        )
    ]
    refused = builder_outcome == "worse"
    return rows, refused


def compose(
    *,
    parent: TierMeasured,
    candidate: TierMeasured,
    parent_best_task_set: int,
) -> Scorecard:
    """Compose the tiers and compute the candidate's verdict, in order (GEN-R20 to GEN-R28).

    The comparison walks the tiers in their deciding order, one function per
    tier, and stops at the first refusal. Each later tier learns whether an
    earlier one stopped the run, so its unmade rows carry ``verdict=None`` --
    "not counted" -- because the comparison already ended (GEN-E13). The
    parent's numbers come from its scorecard; ``parent_best_task_set`` is the
    best result on record (GEN-R26). The builder test is counted from the
    parent with the builder test's own tolerance and floor (GEN-R28).
    """
    must_not_lose_rows, must_not_lose_refused = _tier_must_not_lose(parent, candidate)
    task_rows, task_refused = _tier_must_not_get_worse(
        candidate, parent_best_task_set, stopped=must_not_lose_refused
    )
    builder_rows, builder_refused = _tier_builder(
        parent, candidate, stopped=must_not_lose_refused or task_refused
    )
    refused = must_not_lose_refused or task_refused or builder_refused
    rows = (*must_not_lose_rows, *task_rows, *builder_rows)
    return Scorecard(rows=rows, verdict="refused" if refused else "qualified")


def validate_parent_ready(
    *,
    parent: TierMeasured,
    task_set_parent_best: int | None,
    builder_set: Sequence[object] | None,
) -> None:
    """GEN-R29: no build starts before the parent counts and the set is named.

    Unknown is never a pass. A build does not start before the parent's
    scorecard has a value in the first two tiers and the builder set is named.
    An unreadable parent count in the first two tiers, or an unnamed -- or not
    five-slice -- builder set, raises, so the caller is told exactly what must
    be there before it asks the candidate to deliver anything.
    """
    missing: list[str] = []
    if parent.must_not_lose_built is None:
        missing.append("the parent's must-not-lose count")
    if task_set_parent_best is None:
        missing.append("the parent's task-set value")
    if builder_set is None:
        missing.append("the builder set")
    if missing:
        msg = "no build starts without " + " and ".join(missing)
        raise ValueError(msg)
    if builder_set is not None:
        name_builder_set(builder_set)


__all__ = [
    "BUILDER_TEST",
    "DECIDING_TIERS",
    "MUST_NOT_GET_WORSE",
    "MUST_NOT_LOSE",
    "REPORTED_ONLY",
    "Scorecard",
    "ScorecardRow",
    "TierMeasured",
    "compose",
    "validate_parent_ready",
]
