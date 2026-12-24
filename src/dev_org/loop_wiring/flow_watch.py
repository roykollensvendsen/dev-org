"""The flow watch's reliefs, built for the board loop (issue #3620).

The rules live in ``core/flow/``; this file only chooses them and the clock,
so ``commands/work.py`` hands the loop a finished step.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from dev_org.core.flow.blocker_relief import READY_RULE, REWORK_RULE, SPLIT_RULE, BlockerRelief
from dev_org.core.flow.hold_failing_split import HOLD_LABEL
from dev_org.core.flow.idle_relief import ReworkRelief
from dev_org.core.flow.lift_held_split import LIFT_EVENTS, LiftHeldSplit
from dev_org.core.flow.rate import read_flow_records
from dev_org.core.flow.stale_quality import StaleQualityWatch, moment
from dev_org.core.labels import READY_LABEL
from dev_org.core.quality import history as quality_history
from dev_org.core.quality import measure as quality_measure

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from dev_org.core.board import BoardIssue


def rework_relief() -> ReworkRelief:
    """The step that lets the next free lane rework a sent-back PR only a pending split holds."""
    return ReworkRelief(clock=lambda: datetime.now(UTC))


class ReliefBoard(Protocol):
    """The board surface marking a blocker ready needs: adding one label (issue #3878)."""

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to the issue."""
        ...


class LiftBoard(Protocol):
    """The board surface lifting a hold needs: removing one label (issue #3688)."""

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Remove one label from the issue."""
        ...


def split_lift_watch(
    trace: Path,
    issues: Callable[[], Sequence[BoardIssue]],
    board: Callable[[], LiftBoard],
    emit: Callable[[str, dict[str, object]], None],
) -> LiftHeldSplit:
    """The flow watch's lift of a split hold whose issue was rewritten, on the trace and the board."""

    def lift(external_id: str) -> None:
        board().remove_issue_label(external_id, HOLD_LABEL)

    return LiftHeldSplit(
        read=lambda: read_flow_records(trace, LIFT_EVENTS),
        issues=issues,
        lift=lift,
        emit=emit,
        clock=lambda: datetime.now(UTC),
    )


def blocker_relief(
    board: Callable[[], ReliefBoard],
    hold: Callable[[str], None],
    release: Callable[[str], None],
    emit: Callable[[str, dict[str, object]], None],
) -> BlockerRelief:
    """The flow watch's relief of a named blocker: ``ready``, a split hold or a rework release."""
    return BlockerRelief(
        actions={
            READY_RULE: lambda item: board().add_issue_label(item, READY_LABEL),
            SPLIT_RULE: hold,
            REWORK_RULE: release,
        },
        emit=emit,
    )


def _merge_moments(trace: Path) -> list[datetime]:
    moments = (moment(r.get("occurred_at")) for r in read_flow_records(trace, ("pr.merged",)))
    return [m for m in moments if m is not None]


def _newest_record(history: Path) -> dict[str, object] | None:
    records = quality_history.read(history)
    return records[-1] if records else None


def stale_quality_watch(
    trace: Path, emit: Callable[[str, dict[str, object]], None], history: Path | None = None
) -> StaleQualityWatch:
    """The flow watch's check that the quality history keeps up with main's merges (issue #3748)."""
    path = quality_measure.history_file() if history is None else history
    return StaleQualityWatch(
        newest=lambda: _newest_record(path), merges=lambda: _merge_moments(trace), emit=emit
    )


__all__ = ["blocker_relief", "rework_relief", "split_lift_watch", "stale_quality_watch"]
