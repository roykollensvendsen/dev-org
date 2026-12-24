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

from dev_org.core.backlog_groom import (
    Emit,
    GroomNeed,
    Propose,
    groom_needs,
    held_back_candidates,
    serve_groom_needs,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.core.board import BoardIssue

__all__ = ["NOTHING_TO_GROOM", "NO_LANE", "NO_STEP", "Propose", "groom_after_empty_look"]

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
    reason = _why_not(candidates, propose, lane_free=lane_free)
    if reason == NO_LANE:
        reason = no_lane or NO_LANE
    if reason or propose is None:
        emit("backlog.groom_skipped", {"reason": reason or NO_STEP})
        return None
    # The caller's step may also carry a standing proposal out (issue #2147),
    # and count failed proposals to hand an issue to a person (issue #3534).
    apply = getattr(propose, "apply", None)
    return serve_groom_needs(candidates, propose, emit, apply, getattr(propose, "failures", None))


def _why_not(candidates: Sequence[BoardIssue], propose: Propose | None, *, lane_free: bool) -> str:
    if propose is None:
        return NO_STEP
    if not lane_free:
        return NO_LANE
    if not groom_needs(candidates) and not held_back_candidates(candidates):
        return NOTHING_TO_GROOM
    return ""
