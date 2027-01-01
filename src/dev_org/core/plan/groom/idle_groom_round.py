"""The loop's idle groom round: groom a waiting issue, or say why not (issue #1836).

The loop calls :func:`groom_after_empty_look` only after a look that picked
nothing. That look already decided no issue can start, so the round does not
ask again whether an issue is a ready slice. Asking again was the fault of
19 December: a ready issue the selection skipped (its files overlapped a
running lane, or a live session held it) still counted as eligible, so the
groom stayed silent while three issues waited to be split.

Each round the groom could have run but did not, the loop writes
``backlog.groom_skipped`` with a ``reason``, so the trace shows why.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.plan.groom.stopped_groom import regroom_stopped
from dev_org.model.backlog.backlog_groom import (
    Emit,
    GroomNeed,
    Propose,
    groom_needs,
    held_back_candidates,
    serve_groom_needs,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.model.board.board import BoardIssue

    #: Files the trim issues full guides need, given the round's issues (issue #3845).
    Trim = Callable[[Sequence[BoardIssue], Emit], object]

__all__ = ["NOTHING_TO_GROOM", "NO_LANE", "NO_STEP", "Propose", "groom_after_empty_look", "groom_free_lanes"]

NO_STEP = "no groom step is wired into the loop"
NO_LANE = "no lane is free"
NOTHING_TO_GROOM = "no issue waits on a split or a missing section"


def groom_after_empty_look(
    candidates: Sequence[BoardIssue],
    propose: Propose | None,
    emit: Emit,
    *,
    lane_free: bool,
    no_lane: str = NO_LANE,
) -> GroomNeed | None:
    """Spend the free lane on the best groom need, or journal why it did not.

    ``no_lane`` is the caller's own words for why no lane is free, so the
    skip names the true cause, such as a stop or a paused engine (issue #3628).
    """
    _file_trims(candidates, propose, emit)
    _close_repeats(candidates, propose, emit)
    _join_small(candidates, propose, emit)
    _draft_coupling(candidates, propose, emit)
    regroom_stopped(candidates, propose, emit)
    reason = _why_not(candidates, propose, lane_free=lane_free)
    if reason == NO_LANE:
        reason = no_lane or NO_LANE
    if reason or propose is None:
        emit("backlog.groom_skipped", {"reason": reason or NO_STEP})
        return None
    return serve_groom_needs(candidates, propose, emit)


def groom_free_lanes(
    candidates: Sequence[BoardIssue], propose: Propose | None, emit: Emit, *, lanes: int
) -> list[GroomNeed]:
    """Groom one issue per free lane, not one a round (issue #3673).

    The first lane journals why it did not groom, as before; each further
    lane takes the next need the round has not served yet.
    """
    first = groom_after_empty_look(candidates, propose, emit, lane_free=True)
    served = [] if first is None else [first]
    while propose is not None and served and len(served) < lanes:
        done = frozenset(need.issue.external_id for need in served)
        need = serve_groom_needs(candidates, propose, emit, served=done)
        if need is None:
            break
        served.append(need)
    return served


def _file_trims(candidates: Sequence[BoardIssue], propose: Propose | None, emit: Emit) -> None:
    """File a trim issue for each full guide a ready issue waits on alone (issue #3845).

    The step's ``trim`` callable files them; a failing one is journaled and the round goes on.
    """
    trim: Trim | None = getattr(propose, "trim", None)
    if trim is None:
        return
    try:
        trim(candidates, emit)
    except (RuntimeError, OSError, ValueError) as error:  # a failed filing must not stop the loop
        emit("backlog.trim_failed", {"error": str(error)})


def _close_repeats(candidates: Sequence[BoardIssue], propose: Propose | None, emit: Emit) -> None:
    """Close the newer issues that repeat an older one under its epic (issue #4083).

    The step's ``repeats`` callable closes them; a failing one is journaled and the round goes on.
    """
    repeats: Trim | None = getattr(propose, "repeats", None)
    if repeats is None:
        return
    try:
        repeats(candidates, emit)
    except (RuntimeError, OSError, ValueError) as error:  # a failed close must not stop the loop
        emit("groom.repeat_failed", {"error": str(error)})


def _join_small(candidates: Sequence[BoardIssue], propose: Propose | None, emit: Emit) -> None:
    """Join two or three small ready issues of one module into one delivery (issue #5775).

    The step's ``joins`` callable decides and writes them; a failing one is journaled and the round goes on.
    """
    joins: Trim | None = getattr(propose, "joins", None)
    if joins is None:
        return
    try:
        joins(candidates, emit)
    except (RuntimeError, OSError, ValueError) as error:  # a failed join must not stop the loop
        emit("groom.join_failed", {"error": str(error)})


def _draft_coupling(candidates: Sequence[BoardIssue], propose: Propose | None, emit: Emit) -> None:
    """Draft one issue for the costliest import no open issue names (issue #4205).

    The step's ``coupling`` callable decides and files it; a failing one is journaled and the round goes on.
    """
    coupling: Trim | None = getattr(propose, "coupling", None)
    if coupling is None:
        return
    try:
        coupling(candidates, emit)
    except (RuntimeError, OSError, ValueError) as error:  # a failed draft must not stop the loop
        emit("backlog.coupling_failed", {"error": str(error)})


def _why_not(candidates: Sequence[BoardIssue], propose: Propose | None, *, lane_free: bool) -> str:
    if propose is None:
        return NO_STEP
    if not lane_free:
        return NO_LANE
    if not groom_needs(candidates) and not held_back_candidates(candidates):
        return NOTHING_TO_GROOM
    return ""
