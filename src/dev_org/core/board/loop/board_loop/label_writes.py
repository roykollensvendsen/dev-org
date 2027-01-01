"""The label writes that have not reached GitHub yet, and the issues they hold (BOARD-R39, issue #5738).

A label steers the pick. When adding or taking off a label fails, the
issue's labels on GitHub are not the ones the loop meant, so the loop does
not pick that issue until the write lands. Every look tries each write
again; the other issues are picked as usual.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.model.board.board_states import BoardWriteError

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.board.loop.already_on_main import AlreadyOnMain, BoardActions

#: The errors a failed label write is told by: GitHub's answer, the network, or the board contract.
WRITE_ERRORS = (BoardWriteError, OSError, RuntimeError)


@dataclass(frozen=True)
class LabelWrite:
    """One label write for one issue: add or take off ``label``, done by ``write``."""

    external_id: str
    label: str
    action: str  # "add" or "remove"
    write: Callable[[], None]

    def words(self) -> str:
        """The write in plain words, as a skip reason names it."""
        if self.action == "add":
            return f"adding the label {self.label!r}"
        return f"taking off the label {self.label!r}"


class PendingLabelWrites:
    """The failed label writes of a run, each tried again at every look."""

    def __init__(self) -> None:
        """Start with no write outstanding."""
        self._pending: dict[tuple[str, str], LabelWrite] = {}

    def attempt(self, write: LabelWrite) -> bool:
        """Run ``write`` once; keep it outstanding when it fails. True when it landed."""
        try:
            write.write()
        except WRITE_ERRORS:
            self._pending[(write.external_id, write.label)] = write
            return False
        self._pending.pop((write.external_id, write.label), None)
        return True

    def retry(self, emit: Callable[[str, dict[str, object]], None]) -> None:
        """Try every outstanding write again; journal each that lands and each that fails again."""
        for write in list(self._pending.values()):
            landed = self.attempt(write)
            kind = "board.label_written" if landed else "board.label_write_failed"
            emit(kind, {"external_id": write.external_id, "label": write.label, "action": write.action})

    def reason(self, external_id: str) -> str | None:
        """Why the issue waits for a label write, or None when none is outstanding for it."""
        writes = [write.words() for write in self._pending.values() if write.external_id == external_id]
        if not writes:
            return None
        return f"a label write has not reached GitHub yet: {', '.join(writes)}"


class HeldLabelActions:
    """The board actions of a verdict, whose label writes never raise (issue #5738).

    A failed write waits in ``pending`` instead, and holds its issue from the
    pick until a later look lands it. Comments and closes are the board's own.
    """

    def __init__(self, board: BoardActions, pending: PendingLabelWrites) -> None:
        """Wrap ``board``; its label writes go through ``pending``."""
        self._board = board
        self.pending = pending

    def comment(self, external_id: str, body: str) -> None:
        """Post ``body`` on the issue, through the wrapped board."""
        self._board.comment(external_id, body)

    def close_as_duplicate(self, external_id: str, of_issue: int) -> None:
        """Close the issue as a duplicate, through the wrapped board."""
        self._board.close_as_duplicate(external_id, of_issue)

    def remove_label(self, external_id: str, label: str) -> None:
        """Take ``label`` off the issue, or keep the write outstanding when it fails."""
        board = self._board
        self.pending.attempt(
            LabelWrite(external_id, label, "remove", lambda: board.remove_label(external_id, label))
        )


def holding_label_writes(stop: AlreadyOnMain, pending: PendingLabelWrites) -> AlreadyOnMain:
    """The already-on-main stop, whose failed label write holds its issue until a look lands it."""
    stop.board = HeldLabelActions(stop.board, pending)
    return stop


__all__ = ["HeldLabelActions", "LabelWrite", "PendingLabelWrites", "holding_label_writes"]
