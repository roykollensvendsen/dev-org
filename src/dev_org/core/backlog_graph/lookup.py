"""One backlog task found by the number a tracker gave it (epic #4283).

When GitHub cannot be read, ``dev-org show <issue>`` asks the backlog for
the task that issue number stands for. A task matches when the tracker
named ``github`` gave it that number, or when its own ID is that number.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.state.models import BacklogTask

__all__ = ["task_for_issue"]


def _matches(task: BacklogTask, number: str) -> bool:
    if task.id == number:
        return True
    return str(task.tracker_numbers.get("github", "")) == number


def task_for_issue(tasks: Iterable[BacklogTask], number: str) -> BacklogTask | None:
    """The task the issue number stands for, or None when the backlog holds none."""
    return next((task for task in tasks if _matches(task, number)), None)
