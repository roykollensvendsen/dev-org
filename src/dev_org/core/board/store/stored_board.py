"""The open tasks the store keeps, read as the board would show them (issue #4630).

GitHub still decides whenever it answers (docs/design/own-backlog.md, step
2). When its issues cannot be read, a view can still be drawn from the
stored tasks: each open task becomes the ``BoardIssue`` its issue would have
been, and its dependencies become links between issue numbers. A task with
no number in GitHub is left out, since every view names issues by number.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from dev_org.foundation.state.models import BacklogTask

__all__ = ["STORED_NOTICE", "TRACKER", "open_issues", "stored_edges"]

#: The tracker whose numbers the views name issues by.
TRACKER = "github"

#: The one line a view prints when it shows the stored copy.
STORED_NOTICE = "shown from the stored copy of the tasks: GitHub's issues cannot be read"

#: The statuses of a task that is done with.
_FINISHED = frozenset({"delivered", "closed"})

_ISSUE_TASK_ID = re.compile(r"^t-GH-(\d+)$")


def _number(task: BacklogTask) -> int | None:
    """The task's issue number in GitHub, from its tracker numbers or its ID."""
    number = task.tracker_numbers.get(TRACKER)
    if number is not None:
        return number
    named = _ISSUE_TASK_ID.match(task.id)
    return int(named.group(1)) if named else None


def _numbers(tasks: Iterable[BacklogTask]) -> dict[str, int]:
    """Each numbered task's ID and its issue number."""
    found = {task.id: _number(task) for task in tasks}
    return {task_id: number for task_id, number in found.items() if number is not None}


def _dependency_number(task_id: str, numbers: Mapping[str, int]) -> int | None:
    """The issue number a dependency names, also for a task the store does not hold."""
    if task_id in numbers:
        return numbers[task_id]
    named = _ISSUE_TASK_ID.match(task_id)
    return int(named.group(1)) if named else None


def _dependency_states(
    task: BacklogTask, by_id: Mapping[str, BacklogTask], numbers: Mapping[str, int]
) -> dict[str, str]:
    """Each dependency's issue number and whether it is still open."""
    states: dict[str, str] = {}
    for task_id in task.dependencies:
        number = _dependency_number(task_id, numbers)
        if number is None:
            continue
        kept = by_id.get(task_id)
        states[str(number)] = "completed" if kept is not None and kept.status in _FINISHED else "open"
    return states


def _open_numbered(tasks: Iterable[BacklogTask]) -> list[tuple[int, BacklogTask]]:
    """The open tasks with an issue number, by number."""
    numbered = [(_number(task), task) for task in tasks if task.status not in _FINISHED]
    return sorted(((n, task) for n, task in numbered if n is not None), key=lambda pair: pair[0])


def open_issues(tasks: Iterable[BacklogTask]) -> list[BoardIssue]:
    """Every open stored task as the open issue the board would show."""
    every = list(tasks)
    by_id = {task.id: task for task in every}
    numbers = _numbers(every)
    return [
        BoardIssue(
            external_id=str(number),
            title=task.title,
            labels=frozenset(task.labels),
            body=task.text,
            dependencies=_dependency_states(task, by_id, numbers),
        )
        for number, task in _open_numbered(every)
    ]


def stored_edges(tasks: Iterable[BacklogTask]) -> dict[int, list[int]]:
    """Each open task's issue number and the open issues it still waits for."""
    return {
        int(issue.external_id): [int(n) for n, state in issue.dependencies.items() if state == "open"]
        for issue in open_issues(tasks)
    }
