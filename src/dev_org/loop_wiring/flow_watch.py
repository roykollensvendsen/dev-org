"""The flow watch's reliefs, built for the board loop (issue #3620).

The rules live in ``core/flow/``; this file only chooses them and the clock,
so ``commands/work.py`` hands the loop a finished step.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from dev_org.core.decision_hold import read_statuses
from dev_org.core.flow.hold_failing_split import HOLD_LABEL
from dev_org.core.flow.idle_relief import ReworkRelief
from dev_org.core.flow.lift_held_split import LIFT_EVENTS, LiftHeldSplit
from dev_org.core.flow.rate import read_flow_records
from dev_org.core.flow.relief import RELIEF_EVENTS, TopBlockerRelief
from dev_org.core.labels import READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.core.board import BoardIssue


def rework_relief() -> ReworkRelief:
    """The step that lets the next free lane rework a sent-back PR only a pending split holds."""
    return ReworkRelief(clock=lambda: datetime.now(UTC))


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


class ReadyBoard(Protocol):
    """The board surface marking a blocker ready needs: adding one label (issue #3775)."""

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to the issue."""
        ...


def top_blocker_relief(
    trace: Path,
    issues: Callable[[], Sequence[BoardIssue]],
    board: Callable[[], ReadyBoard],
    emit: Callable[[str, dict[str, object]], None],
) -> TopBlockerRelief:
    """The flow watch's relief that marks an idle spell's free top blocker ready, on the trace and board."""

    def mark(external_id: str) -> None:
        board().add_issue_label(external_id, READY_LABEL)

    return TopBlockerRelief(
        read=lambda: read_flow_records(trace, RELIEF_EVENTS),
        issues=issues,
        statuses=lambda: read_statuses(Path.cwd() / "decisions"),
        mark=mark,
        emit=emit,
    )


__all__ = ["rework_relief", "split_lift_watch", "top_blocker_relief"]
