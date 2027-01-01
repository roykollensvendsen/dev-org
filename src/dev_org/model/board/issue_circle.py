"""The circle walk over issue numbers that the board model asks before it judges a slice.

An issue waits on the issues in its ``## Depends on`` list, and an epic waits
on its parts. ``issue_edges`` reads those waits from issue bodies, and
``closing_circle`` says which circle a new wait would close. The leaf holds
no graph library and no board type, so the board can ask without leaning on
the dependency graph module (issue #4999).
"""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Protocol

from dev_org.model.slices.slice_parser import parse_slice

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping


class NumberedIssue(Protocol):
    """What the walk reads of an issue: its number as text and its body."""

    @property
    def external_id(self) -> str:
        """The issue number as the forge writes it."""
        ...

    @property
    def body(self) -> str:
        """The issue text, where ``## Depends on`` lives."""
        ...


def _number(issue: NumberedIssue) -> int | None:
    try:
        return int(issue.external_id)
    except ValueError:
        return None


def issue_edges(issues: Iterable[NumberedIssue]) -> dict[int, list[int]]:
    """Each issue with the issues it waits on; ``Part of epic #E`` adds ``E -> slice``."""
    edges: dict[int, list[int]] = {}
    for issue in issues:
        number = _number(issue)
        if number is None:
            continue
        form = parse_slice(issue.body)
        targets = edges.setdefault(number, [])
        targets.extend(n for n in form.depends_on if n not in targets)
        if form.epic is not None:
            parts = edges.setdefault(form.epic, [])
            if number not in parts:
                parts.append(number)
    return edges


def _path(edges: Mapping[int, Iterable[int]], start: int, goal: int) -> tuple[int, ...] | None:
    came_from: dict[int, int | None] = {start: None}
    queue = deque([start])
    while queue:
        node = queue.popleft()
        if node == goal:
            return _back(came_from, goal)
        for target in edges.get(node, ()):
            if target not in came_from:
                came_from[target] = node
                queue.append(target)
    return None


def _back(came_from: Mapping[int, int | None], goal: int) -> tuple[int, ...]:
    path: list[int] = []
    node: int | None = goal
    while node is not None:
        path.append(node)
        node = came_from[node]
    return tuple(reversed(path))


def closing_circle(edges: Mapping[int, Iterable[int]], source: int, target: int) -> tuple[int, ...] | None:
    """The shortest circle the new wait ``source -> target`` would close, or None.

    A self-link is the circle ``#n -> #n``; otherwise the wait closes a circle
    exactly when ``target`` already waits, through some chain, on ``source``.
    """
    if source == target:
        return (source, source)
    back = _path(edges, target, source)
    return None if back is None else (source, *back)
