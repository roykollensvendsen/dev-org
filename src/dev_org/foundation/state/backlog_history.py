"""The kept changes to backlog tasks, and the backlog rebuilt from them (issue #4286).

Both stores keep every change to a task as a row that is only ever added.
This module works out which fields a save changed, and replays the rows to
show the tasks and their dependency graph as they were at any earlier time.
It opens no database; both stores call it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.foundation.state.models import BacklogChange, BacklogTask

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime


def changed_fields(old: BacklogTask | None, new: BacklogTask) -> dict[str, Any]:
    """The fields of ``new`` that differ from ``old``; every field for a new task."""
    after = new.model_dump(mode="json")
    if old is None:
        return after
    before = old.model_dump(mode="json")
    return {name: value for name, value in after.items() if before.get(name) != value}


def keeping_history(old: BacklogTask | None, new: BacklogTask) -> BacklogTask:
    """``new``, with the tracker history ``old`` holds when ``new`` brings none (issue #4288).

    The history import copies an issue's comments and dates once; the fill at
    each look saves the open issue again without them. Both stores call this
    before they save, so a look never erases a copied history.
    """
    if new.history is not None or old is None or old.history is None:
        return new
    return new.model_copy(update={"history": old.history})


def change_for(old: BacklogTask | None, new: BacklogTask, *, by: str, at: datetime) -> BacklogChange | None:
    """The change row a save adds, or None when the save changes nothing."""
    changed = changed_fields(old, new)
    if not changed:
        return None
    return BacklogChange(task_id=new.id, changed_at=at, changed_by=by, changed=changed)


def tasks_at(changes: Iterable[BacklogChange], at: datetime) -> dict[str, BacklogTask]:
    """Every task as it stood at ``at``, rebuilt from the kept changes alone."""
    fields: dict[str, dict[str, Any]] = {}
    for change in sorted(changes, key=lambda c: c.changed_at):
        if change.changed_at > at:
            break
        fields.setdefault(change.task_id, {}).update(change.changed)
    return {task_id: BacklogTask.model_validate(values) for task_id, values in fields.items()}


def graph_at(changes: Iterable[BacklogChange], at: datetime) -> dict[str, tuple[str, ...]]:
    """The dependency graph at ``at``: each task with the tasks it waited for."""
    return {task_id: tuple(task.dependencies) for task_id, task in tasks_at(changes, at).items()}


__all__ = ["change_for", "changed_fields", "graph_at", "keeping_history", "tasks_at"]
