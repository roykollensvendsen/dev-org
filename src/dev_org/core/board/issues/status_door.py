"""The front door the status and health commands read the board through (issue #3519).

A command may not reach an adapter (epic #3322). This door takes the board
reader the caller chose (ADR-DEV-012), the service's GitHub or local board,
and returns what ``dev-org status`` and ``dev-org health`` read of it: every
open issue as the selector sees it. ``dev-org ready-check`` reads the
states of an issue's dependencies and the size of the experts it names
through the same door (issue #3531). It knows only the contract of a reader,
never which board stands behind it. A failure to read is the caller's to
name, because each view says it in its own words.

The two commands take everything else they read of the core here too
(issue #4038): the selector's rules for one issue, the loop's process
lines, its unexpected death and the pause it stands on (issue #5664), the ready issues
whose text has a fault (issue #5701), the
FLOW figures, the work view, the events that are no sign of life (issue
#5494) and the stalls the stall watch remembers (issue #5549). Each is
handed on unchanged, so the commands no longer know which core module holds
it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from dev_org.core.board.issues import ready_faults as _ready_faults
from dev_org.core.board.issues.ready_faults import ReadyFault
from dev_org.core.board.issues.work_view import STALE_AFTER, WorkRecords, WorkView
from dev_org.core.board.loop import fix_hold as _fix_hold
from dev_org.core.board.loop import loop_handover as _loop_handover
from dev_org.core.board.loop import loop_pause as _loop_pause
from dev_org.core.observe.flow.flow import rate as _flow_rate
from dev_org.core.observe.views.views.issue_state import NOT_A_SIGN_OF_LIFE, is_known, is_sign_of_life
from dev_org.core.observe.watch import stall_memory as _stall_memory
from dev_org.model.board import board as _board
from dev_org.model.board import board_files as _board_files
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Set as AbstractSet
    from datetime import datetime
    from pathlib import Path

#: The event types the FLOW row reads from the trace (issue #6750).
FLOW_KINDS = frozenset(_flow_rate.FLOW_KINDS)

__all__ = [
    "FLOW_KINDS",
    "NOT_A_SIGN_OF_LIFE",
    "STALE_AFTER",
    "BoardIssue",
    "ClosedStateReads",
    "ExpertLineReads",
    "OpenIssueReads",
    "ReadyFault",
    "WorkRecords",
    "WorkView",
    "closed_states",
    "dead_picker",
    "eligible",
    "expected_files",
    "expert_lines",
    "flow_document",
    "flow_lines",
    "is_known",
    "is_sign_of_life",
    "loop_lines",
    "open_dependencies",
    "open_issues",
    "priority_of",
    "ready_faults",
    "remembered_stalls",
    "select",
    "standing_fix_hold",
    "standing_pause",
]


def eligible(issue: BoardIssue) -> str | None:
    """Why the selector would skip ``issue``, or None when it may be picked."""
    return _board.eligible(issue)


def priority_of(issue: BoardIssue) -> int:
    """The selector's priority of ``issue``; a lower number goes first."""
    return _board.priority_of(issue)


def select(issues: list[BoardIssue], *, running_files: Iterable[frozenset[str]] = ()) -> BoardIssue | None:
    """The issue the selector would pick next, or None when nothing is ready."""
    return _board.select(issues, running_files=running_files)


def ready_faults(issues: Iterable[BoardIssue]) -> list[ReadyFault]:
    """Each open issue marked ready whose text has a fault, with its first fault (issue #5701)."""
    return _ready_faults.ready_faults(issues)


def open_dependencies(issue: BoardIssue) -> frozenset[str]:
    """The issue numbers ``issue`` still waits on."""
    return _board.open_dependencies(issue)


def expected_files(body: str) -> frozenset[str]:
    """The files an issue body names under its expected files."""
    return _board_files.expected_files(body)


def loop_lines() -> list[str]:
    """One line per loop process this machine runs."""
    return _loop_handover.status_lines()


def dead_picker(trace: Path) -> _loop_handover.DeadPicker | None:
    """The loop that died while it picked work, or None; ``trace`` dates its last event."""
    return _loop_handover.dead_picker(trace)


def standing_pause(trace: Path) -> _loop_pause.StandingPause | None:
    """The pause the loop now stands on, read from ``trace``, or None (issue #5664)."""
    return _loop_pause.standing_pause(trace, _loop_handover.picking_since())


def standing_fix_hold(trace: Path) -> _fix_hold.StandingFixHold | None:
    """The hold for fixes the loop now stands on, read from ``trace``, or None (issue #6675)."""
    return _fix_hold.standing_fix_hold(trace, _loop_handover.picking_since())


def flow_lines(trace: Path, now: datetime | None = None) -> list[str]:
    """The FLOW row of ``dev-org status``, read from ``trace``."""
    return _flow_rate.status_lines(trace, now)


def flow_document(trace: Path, now: datetime | None = None) -> dict[str, object]:
    """The FLOW figures of the status document, read from ``trace``."""
    return _flow_rate.status_document(trace, now)


def remembered_stalls(now: datetime) -> list[dict[str, object]]:
    """The open stalls the stall watch's own memory holds (issue #5549)."""
    return _stall_memory.open_stalls(now)


class OpenIssueReads(Protocol):
    """What the door reads of a board: every open issue of one repository."""

    def __call__(self, repo: str, /) -> list[BoardIssue]:
        """Every open issue of ``repo``; raises when the board cannot be read."""
        ...


class ClosedStateReads(Protocol):
    """What the door reads of numbers off the open board: each one's closed state."""

    def __call__(self, repo: str, numbers: AbstractSet[str], /) -> dict[str, str]:
        """The state of each number that is no open issue; a number no read shows is left out."""
        ...


class ExpertLineReads(Protocol):
    """What the door reads of the experts a body names: each one's line count on main."""

    def __call__(self, repo: str, body: str, /) -> dict[str, int]:
        """Each named expert's line count; a file that cannot be read is left out."""
        ...


def closed_states(read: ClosedStateReads, repo: str, numbers: AbstractSet[str]) -> dict[str, str]:
    """The state of each dependency number off the open board (issue #3531).

    Nothing is read when no number is asked for.
    """
    if not numbers:
        return {}
    return read(repo, numbers)


def expert_lines(read: ExpertLineReads, repo: str, body: str) -> dict[str, int]:
    """The line count of each expert ``body`` names, as the caller's reader sees it (issue #3531)."""
    return read(repo, body)


def open_issues(read: OpenIssueReads, repo: str) -> list[BoardIssue]:
    """Every open issue of ``repo``, as the selector sees it; raises when unreadable.

    ``repo`` is a GitHub ``owner/name`` or ``local:<directory>``; the reader
    the caller chose decides how either is read.
    """
    return read(repo)
