"""The flow watch's reliefs and holds, built for the board loop (issue #3620).

The rules live in ``core/flow/``; this file only chooses them and the clock,
so ``commands/work.py`` hands the loop a finished step.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from dev_org.core.backlog_groom import groom_needs
from dev_org.core.decision_hold import read_statuses
from dev_org.core.flow.fix_effect import FixEffectWatch
from dev_org.core.flow.hold_and_move_on import EVENTS as TIMED_HOLD_EVENTS
from dev_org.core.flow.hold_and_move_on import HoldAndMoveOn
from dev_org.core.flow.hold_failing_split import HOLD_LABEL
from dev_org.core.flow.idle_relief import ReworkRelief
from dev_org.core.flow.lift_held_split import LIFT_EVENTS, LiftHeldSplit
from dev_org.core.flow.losses_daily import DailyLosses
from dev_org.core.flow.losses_daily import read_records as read_losses_records
from dev_org.core.flow.rate import read_flow_records, watched
from dev_org.core.flow.ready_top_blocker import EVENTS as READY_EVENTS
from dev_org.core.flow.ready_top_blocker import ReadyTopBlocker
from dev_org.core.flow.same_test_hold import EVENTS as SAME_TEST_EVENTS
from dev_org.core.flow.same_test_hold import HOLD_LABEL as SAME_TEST_LABEL
from dev_org.core.flow.same_test_hold import MOVE_EVENTS, HoldSameTest, MoveSameTestHold, with_failure
from dev_org.core.flow.sandbox_due import EVENTS as SANDBOX_EVENTS
from dev_org.core.flow.sandbox_due import SANDBOX_DUE, SandboxDueWatch
from dev_org.core.flow.set_aside_report import EVENTS as SET_ASIDE_EVENTS
from dev_org.core.flow.set_aside_report import GROWING as SET_ASIDE_GROWING
from dev_org.core.flow.set_aside_report import DailySetAside
from dev_org.core.flow.silent_rule import EVENTS as SILENT_EVENTS
from dev_org.core.flow.silent_rule import SILENT as RULE_SILENT
from dev_org.core.flow.silent_rule import SilentRuleWatch
from dev_org.core.flow.stale_quality import StaleQualityWatch, moment
from dev_org.core.flow.stopped_count import GROWING as STOPPED_GROWING
from dev_org.core.flow.stopped_count import StoppedCountWatch
from dev_org.core.labels import NEEDS_HUMAN_LABEL, READY_LABEL, TYPE_DELIVERY_LABEL
from dev_org.core.quality import history as quality_history
from dev_org.core.quality import measure as quality_measure
from dev_org.loop_wiring.flow_lesson import file_lesson
from dev_org.loop_wiring.snapshot_leaks import leak_counts

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.core.board import BoardIssue


def rework_relief() -> ReworkRelief:
    """The step that lets the next free lane rework a sent-back PR only a pending split holds."""
    return ReworkRelief(clock=lambda: datetime.now(UTC))


def timed_split_hold_watch(
    trace: Path,
    issues: Callable[[], Sequence[BoardIssue]],
    emit: Callable[[str, dict[str, object]], None],
    *,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> HoldAndMoveOn:
    """The flow watch's timed hold of a top blocker whose split keeps failing (issue #3955).

    It must run before ``split_hold_watch``: either hold starts the failure
    count again, and that one waits for a person to remove its label.
    """
    return HoldAndMoveOn(
        read=lambda: read_flow_records(trace, TIMED_HOLD_EVENTS),
        queue=lambda: [need.issue for need in groom_needs(issues())],
        emit=emit,
        clock=now,
    )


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
    """The board surface marking a blocker ready needs: adding one label (issue #3889)."""

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to the issue."""
        ...


def ready_blocker_watch(
    trace: Path,
    issues: Callable[[], Sequence[BoardIssue]],
    board: Callable[[], ReadyBoard],
    emit: Callable[[str, dict[str, object]], None],
) -> ReadyTopBlocker:
    """The flow watch's relief that labels an idle spell's top blocker ready, on the trace and the board."""

    def mark(external_id: str) -> None:
        board().add_issue_label(external_id, READY_LABEL)

    return ReadyTopBlocker(
        read=lambda: read_flow_records(trace, READY_EVENTS),
        issues=issues,
        mark=mark,
        emit=emit,
        # A blocker under a decision the owner has not accepted is left alone (issue #3943).
        decisions=lambda: read_statuses(Path.cwd() / "decisions"),
    )


class SameTestBoard(Protocol):
    """The board surface holding an issue needs: one comment and one label (issue #3794)."""

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on the issue."""
        ...

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to the issue."""
        ...


class BodyBoard(Protocol):
    """The board surface writing an issue's body needs (issue #4810)."""

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Change the issue's fields, such as its body."""
        ...


def _body_note(
    issues: Callable[[], Sequence[BoardIssue]], board: Callable[[], BodyBoard]
) -> Callable[[str, str], None]:
    """Write a hold's failure section into the issue body, in place of an earlier one.

    An issue the board read does not show is left alone, so its body is never replaced.
    """

    def note(external_id: str, section: str) -> None:
        found = (i.body for i in issues() if i.external_id.removeprefix("GH-") == external_id)
        body = next(found, None)
        if body is not None:
            board().update_issue(external_id, {"body": with_failure(body, section)})

    return note


def same_test_hold_watch(
    trace: Path,
    board: Callable[[], SameTestMoveBoard],
    emit: Callable[[str, dict[str, object]], None],
    issues: Callable[[], Sequence[BoardIssue]] | None = None,
) -> HoldSameTest:
    """The flow watch's hold of an issue whose last three attempts failed one test (issues #3794, #4810)."""

    def hold(external_id: str, comment: str) -> None:
        opened = board()
        opened.add_issue_comment(external_id, comment)
        opened.add_issue_label(external_id, SAME_TEST_LABEL)

    note = _body_note(issues, board) if issues is not None else None
    return HoldSameTest(
        read=lambda: read_flow_records(trace, SAME_TEST_EVENTS), hold=hold, emit=emit, note=note
    )


class SameTestMoveBoard(SameTestBoard, LiftBoard, BodyBoard, Protocol):
    """The board surface moving an old same-test hold needs: add one label, remove another (issue #4810)."""


def same_test_move_watch(
    trace: Path,
    issues: Callable[[], Sequence[BoardIssue]],
    board: Callable[[], SameTestMoveBoard],
    emit: Callable[[str, dict[str, object]], None],
) -> MoveSameTestHold:
    """The flow watch's move of a same-test hold off ``needs:human`` onto the groomer's path (issue #4810)."""

    def waits(external_id: str) -> bool:
        found = (i.labels for i in issues() if i.external_id.removeprefix("GH-") == external_id)
        return NEEDS_HUMAN_LABEL in next(found, frozenset())

    def move(external_id: str) -> None:
        opened = board()
        opened.add_issue_label(external_id, SAME_TEST_LABEL)
        opened.remove_issue_label(external_id, NEEDS_HUMAN_LABEL)

    return MoveSameTestHold(
        read=lambda: read_flow_records(trace, MOVE_EVENTS), waits=waits, move=move, emit=emit
    )


def same_test_watches[Result](
    check: Callable[[], Result],
    trace: Path,
    issues: Callable[[], Sequence[BoardIssue]] | None,
    board: Callable[[], SameTestMoveBoard],
    emit: Callable[[str, dict[str, object]], None],
) -> Callable[[], Result]:
    """``check`` followed by the same-test hold, and by the move of old holds when the board is read."""
    check = watched(check, same_test_hold_watch(trace, board, emit, issues))
    if issues is None:
        return check
    return watched(check, same_test_move_watch(trace, issues, board, emit))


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


def stopped_count_watch(
    issues: Callable[[], Sequence[BoardIssue]],
    board: Callable[[], object],
    emit: Callable[[str, dict[str, object]], None],
    *,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> StoppedCountWatch:
    """The flow watch's count of ``stopped`` issues, with a lesson filed when they grow (issue #4109)."""

    def emit_and_file(kind: str, data: dict[str, object]) -> None:
        emit(kind, data)
        if kind == STOPPED_GROWING:
            decision = {"action": "file", "title": data["title"], "body": data["body"], "subject": "stopped"}
            file_lesson(decision, board, emit, rule=STOPPED_GROWING)

    return StoppedCountWatch(issues=issues, emit=emit_and_file, now=now)


def silent_rule_watch(
    trace: Path,
    board: Callable[[], object],
    emit: Callable[[str, dict[str, object]], None],
    *,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> SilentRuleWatch:
    """The flow watch's check that its own rules act, with a lesson filed for a silent one (issue #4446)."""

    def emit_and_file(kind: str, data: dict[str, object]) -> None:
        emit(kind, data)
        if kind == RULE_SILENT:
            decision = {
                "action": "file",
                "title": data["title"],
                "body": data["body"],
                "subject": data["rule"],
            }
            file_lesson(decision, board, emit, rule=RULE_SILENT)

    return SilentRuleWatch(read=lambda: read_flow_records(trace, SILENT_EVENTS), emit=emit_and_file, now=now)


def daily_losses_watch(
    trace: Path,
    emit: Callable[[str, dict[str, object]], None],
    *,
    issues: Callable[[], Sequence[BoardIssue]] | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> DailyLosses:
    """The flow watch's daily sum of what stopped work, by cause, as ``flow.losses`` (issue #4500).

    Given the board's ``issues``, a stop whose issue is no longer open stands
    still for no time; a board that cannot be read leaves the sum without it.
    """

    def open_issues() -> set[str] | None:
        if issues is None:
            return None
        try:
            return {issue.external_id.removeprefix("GH-").removeprefix("#") for issue in issues()}
        except RuntimeError, OSError, ValueError:  # a failed board read must not stop the loop
            return None

    return DailyLosses(read=lambda: read_losses_records(trace), emit=emit, open_issues=open_issues, now=now)


def daily_set_aside_watch(
    trace: Path,
    issues: Callable[[], Sequence[BoardIssue]],
    board: Callable[[], object],
    emit: Callable[[str, dict[str, object]], None],
    *,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> DailySetAside:
    """The flow watch's daily count of work set aside, with a lesson when it keeps growing (issue #4498)."""

    def emit_and_file(kind: str, data: dict[str, object]) -> None:
        emit(kind, data)
        if kind == SET_ASIDE_GROWING:
            decision = {
                "action": "file",
                "title": data["title"],
                "body": data["body"],
                "subject": data["cause"],
            }
            file_lesson(decision, board, emit, rule=SET_ASIDE_GROWING)

    return DailySetAside(
        read=lambda: read_flow_records(trace, SET_ASIDE_EVENTS), issues=issues, emit=emit_and_file, now=now
    )


#: The labels the sandbox lesson carries: the normal queue, waiting for the owner's decision.
SANDBOX_LABELS = ("prio:2", NEEDS_HUMAN_LABEL, TYPE_DELIVERY_LABEL)


def sandbox_due_watch(
    trace: Path,
    issues: Callable[[], Sequence[BoardIssue]],
    board: Callable[[], object],
    emit: Callable[[str, dict[str, object]], None],
    *,
    work: Path,
) -> SandboxDueWatch:
    """The flow watch's sandbox lesson when snapshot-only changes keep coming back (DEL-R38, issue #5062).

    ``work`` is the folder of the working copies whose test sessions left their reports.
    """

    def emit_and_file(kind: str, data: dict[str, object]) -> None:
        emit(kind, data)
        if kind == SANDBOX_DUE:
            file_lesson(data, board, emit, rule=SANDBOX_DUE, labels=SANDBOX_LABELS)

    return SandboxDueWatch(
        counts=leak_counts(work),
        read=lambda: read_flow_records(trace, SANDBOX_EVENTS),
        issues=issues,
        emit=emit_and_file,
    )


def daily_counts(
    trace: Path,
    issues: Callable[[], Sequence[BoardIssue]],
    board: Callable[[], object],
    emit: Callable[[str, dict[str, object]], None],
    work: Path,
) -> list[DailySetAside | SandboxDueWatch]:
    """The daily count of work set aside and the sandbox lesson, in the order the loop runs them."""
    return [
        daily_set_aside_watch(trace, issues, board, emit),
        sandbox_due_watch(trace, issues, board, emit, work=work),
    ]


def fix_effect_watch(
    trace: Path,
    board: Callable[[], object],
    emit: Callable[[str, dict[str, object]], None],
    *,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> FixEffectWatch:
    """The flow watch's check that a closed lesson for a cause of loss helped, a week on (issue #4502)."""
    return FixEffectWatch(read=lambda: read_losses_records(trace), board=board, emit=emit, now=now)


__all__ = [
    "daily_counts",
    "daily_losses_watch",
    "daily_set_aside_watch",
    "fix_effect_watch",
    "ready_blocker_watch",
    "rework_relief",
    "same_test_hold_watch",
    "same_test_move_watch",
    "same_test_watches",
    "sandbox_due_watch",
    "silent_rule_watch",
    "split_lift_watch",
    "stale_quality_watch",
    "stopped_count_watch",
    "timed_split_hold_watch",
]
