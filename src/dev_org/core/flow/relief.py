"""Mark ready the issue an idle spell's waiting issues wait on most (issue #3810, epic #3611).

On 24 December seven ready issues waited on issue #3325, which was never
labelled ``ready`` (issue #3606). When the idle watch records ``flow.idle``,
this relief takes the spell's ``top_blocker``: if it is an open issue on the
board that meets the slice grammar in every way but the ``ready`` label, it
labels the issue ``ready`` and records one ``flow.relieved``. A blocker with
``needs:human`` or any other slice fault is left alone. The label is kept in
:class:`ReadyMarks`, so its undo takes back only what this relief added.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.board import slice_reasons
from dev_org.core.flow.ready_blocker_relief import ReadyMarks, relieved_record
from dev_org.core.labels import READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.core.board import BoardIssue

#: The one slice reason this relief removes by acting.
_NOT_READY = "it is not labelled ready"


def _key(item: str) -> str:
    return item.removeprefix("PR ").removeprefix("#").removeprefix("GH-")


def relievable(item: str, issues: Sequence[BoardIssue]) -> BoardIssue | None:
    """The board issue named by ``item`` when only the ``ready`` label stands between it and a slice."""
    if item.startswith("PR "):
        return None
    found = [issue for issue in issues if _key(issue.external_id) == _key(item)]
    if not found or READY_LABEL in found[0].labels:
        return None
    faults = [reason for reason in slice_reasons(found[0], issues) if reason != _NOT_READY]
    return None if faults else found[0]


@dataclass
class BlockerRelief:
    """On ``flow.idle``, label the top blocker ``ready`` and record ``flow.relieved``."""

    marks: ReadyMarks
    issues: Callable[[], Sequence[BoardIssue]]
    emit: Callable[[str, dict[str, object]], None]

    def on_idle(self, spell: Mapping[str, object]) -> bool:
        """Relieve the spell when its top blocker qualifies; True when the label was added."""
        top = spell.get("top_blocker")
        if not isinstance(top, dict):
            return False
        board = list(self.issues())
        blocker = relievable(str(top.get("item") or ""), board)
        if blocker is None:
            return False
        self.marks.mark(blocker.external_id)
        waiting = [str(issue) for issue in top.get("issues") or []]
        self.emit("flow.relieved", relieved_record(blocker.external_id, waiting))
        return True


__all__ = ["BlockerRelief", "relievable"]
