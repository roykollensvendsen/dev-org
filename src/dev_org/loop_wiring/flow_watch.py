"""The flow watch's reliefs, built for the board loop (issue #3620).

The rules live in ``core/flow/``; this file only chooses them and the clock,
so ``commands/work.py`` hands the loop a finished step.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from dev_org.core.flow.hold_failing_split import HOLD_LABEL
from dev_org.core.flow.idle_relief import ReworkRelief
from dev_org.core.flow.lift_held_split import LIFT_EVENTS, LiftHeldSplit
from dev_org.core.flow.rate import read_flow_records
from dev_org.core.flow.same_test_hold import HOLD_EVENTS as SAME_TEST_EVENTS
from dev_org.core.flow.same_test_hold import HOLD_LABEL as SAME_TEST_LABEL
from dev_org.core.flow.same_test_hold import SameTestHold

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from dev_org.core.board import BoardIssue


class HoldBoard(Protocol):
    """The board surface holding an issue needs: one comment and one label (issue #3794)."""

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to the issue."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on the issue."""
        ...


def same_test_watch(
    trace: Path, board: Callable[[], HoldBoard], emit: Callable[[str, dict[str, object]], None]
) -> SameTestHold:
    """The flow watch's hold of an issue whose last attempts failed one test, on the trace and board."""

    def hold(external_id: str, comment: str) -> None:
        opened = board()
        opened.add_issue_comment(external_id, comment)
        opened.add_issue_label(external_id, SAME_TEST_LABEL)

    return SameTestHold(read=lambda: read_flow_records(trace, SAME_TEST_EVENTS), hold=hold, emit=emit)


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


__all__ = ["rework_relief", "split_lift_watch"]
