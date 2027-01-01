"""Edit one stored task on the board and in the store in one step (issue #4667).

Epic #4283 moves the backlog into dev-org's own store. Until now an agent
changed a task's title, text, priority or labels with GitHub's own tool, so
the store learnt of it only at the next look and kept no author for it. This
module makes that edit itself: it works out the task after the edit, writes
the changed fields to the board through its contract, then saves the task, so
the store keeps one change row naming the fields and who made them. Step 4 of
the plan (docs/design/own-backlog.md) only swaps which of the two writes
comes first. It reads no tracker and no disk itself: the caller hands in the
store, the board and whether the issue still waits in the inbox.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from dev_org.foundation.archive.backlog.fill import PRIORITY_LABELS, Priority, priority_of

if TYPE_CHECKING:
    from datetime import datetime

    from dev_org.foundation.state.models import BacklogChange, BacklogTask
    from dev_org.foundation.state.store import BacklogStore

#: The board label that sets each store-level priority (BOARD-R36).
LABEL_OF: dict[str, str] = {level: label for label, level in PRIORITY_LABELS.items()}


class IssueBoard(Protocol):
    """The one board call an edit makes: the board contract's ``update_issue``."""

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Update only the owned fields of an issue."""
        ...


class EditRefusedError(Exception):
    """An edit dev-org will not make; ``reason`` says why, and nothing changed."""

    def __init__(self, number: int, reason: str) -> None:
        """Keep the issue's number and the reason for the refusal."""
        super().__init__(f"#{number}: {reason}")
        self.number = number
        self.reason = reason


@dataclass(frozen=True)
class Stamp:
    """Who makes a change, and when; the store keeps both on the change row."""

    by: str
    at: datetime


@dataclass(frozen=True)
class Edit:
    """What an agent asked to change in issue ``number``; a field left None or empty is kept."""

    number: int
    title: str | None = None
    text: str | None = None
    priority: Priority | None = None
    add_labels: tuple[str, ...] = ()
    remove_labels: tuple[str, ...] = ()


def edited(task: BacklogTask, edit: Edit) -> BacklogTask:
    """The task as the edit leaves it; a priority is carried by its ``prio:`` label."""
    labels = (set(task.labels) | set(edit.add_labels)) - set(edit.remove_labels)
    if edit.priority is not None:
        labels = {label for label in labels if label not in PRIORITY_LABELS} | {LABEL_OF[edit.priority]}
    return task.model_copy(
        update={
            "title": task.title if edit.title is None else edit.title,
            "text": task.text if edit.text is None else edit.text,
            "labels": sorted(labels),
            "priority": priority_of(labels),
        },
        deep=True,
    )


def board_fields(before: BacklogTask, after: BacklogTask) -> dict[str, object]:
    """The board's fields that differ between the two, named as the board names them."""
    pairs = {
        "title": ("title", after.title),
        "text": ("body", after.text),
        "labels": ("labels", after.labels),
    }
    return {name: value for field, (name, value) in pairs.items() if getattr(before, field) != value}


def edit_task(
    store: BacklogStore, board: IssueBoard, edit: Edit, stamp: Stamp, *, in_inbox: bool = False
) -> BacklogChange | None:
    """Write the edit to the board, then to the store; the kept change, or None.

    An issue that waits in the inbox, or a number the store does not hold,
    raises ``EditRefusedError`` before anything is written. An edit that
    changes nothing makes no board call and keeps no change row.
    """
    before = _accepted_task(store, edit.number, in_inbox=in_inbox)
    after = edited(before, edit)
    fields = board_fields(before, after)
    if not fields:
        return None
    board.update_issue(str(edit.number), fields)
    return store.save_backlog_task(after, by=stamp.by, at=stamp.at)


def _accepted_task(store: BacklogStore, number: int, *, in_inbox: bool) -> BacklogTask:
    """The stored task with this number, or the refusal that says why there is none."""
    if in_inbox:
        raise EditRefusedError(number, "it waits in the inbox: the owner has not accepted it as a task")
    task = store.get_backlog_task(f"t-GH-{number}")
    if task is None:
        raise EditRefusedError(number, "the store holds no task with this number")
    return task


__all__ = [
    "LABEL_OF",
    "Edit",
    "EditRefusedError",
    "IssueBoard",
    "Stamp",
    "board_fields",
    "edit_task",
    "edited",
]
