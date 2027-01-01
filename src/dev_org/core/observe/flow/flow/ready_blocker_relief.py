"""Record the groomer's ``ready`` label on a waited-on issue as a relief, and undo it (issue #3681).

On 23 December seven ready issues waited on issue #3325, which nobody had
labelled ``ready``, so no lane could take it (issue #3606). The idle groom
step now adds the label once the blocker passes the ready check, and records
it as one ``flow.relieved`` with rule :data:`RULE`, the blocker, the waiting
issues it frees, and the ready check as evidence. That shape lives in
``core/waiting_blockers.py``, which the groom code may import. This module
keeps which labels the groomer added, so that :meth:`ReadyMarks.undo` takes
back only those, never one a person added.
Writing to the board is the caller's job (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from dev_org.model.board.waiting_blockers import READY_RELIEF_RULE, READY_UNDO_HINT, ready_relief_record
from dev_org.model.names.labels import READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable

#: The rule ``flow.relieved`` names for this relief.
RULE = READY_RELIEF_RULE

#: The event an undone relief is recorded as.
UNDONE = "flow.relief_undone"

#: How a person takes the relief back, quoted in its evidence.
UNDO_HINT = READY_UNDO_HINT

#: The ``flow.relieved`` payload for one blocker the groomer labelled ``ready``.
relieved_record = ready_relief_record


class LabelBoard(Protocol):
    """The board surface marking and unmarking an issue needs."""

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to the issue."""
        ...

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Remove one label from the issue."""
        ...


@dataclass
class ReadyMarks:
    """The ``ready`` labels the groomer added, so its undo removes only those."""

    board: Callable[[], LabelBoard]
    added: set[str] = field(default_factory=set)

    def mark(self, blocker: str, *, already_ready: bool = False) -> None:
        """Add ``ready`` to the blocker; a failure raises and nothing is remembered."""
        self.board().add_issue_label(blocker, READY_LABEL)
        if not already_ready:
            self.added.add(blocker)

    def undo(self, blocker: str, emit: Callable[[str, dict[str, object]], None]) -> bool:
        """Remove the ``ready`` the groomer added and record it; False for a label a person added."""
        if blocker not in self.added:
            return False
        self.board().remove_issue_label(blocker, READY_LABEL)
        self.added.discard(blocker)
        emit(UNDONE, {"rule": RULE, "item": blocker, "removed": READY_LABEL})
        return True


__all__ = ["RULE", "UNDONE", "UNDO_HINT", "LabelBoard", "ReadyMarks", "relieved_record"]
