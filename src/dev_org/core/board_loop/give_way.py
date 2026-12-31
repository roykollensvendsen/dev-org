"""A pick that failed twice gives way to ready work of its priority (issue #4785).

An issue that has failed twice is picked after every other ready issue of
its priority or better, so stuck work never holds a lane that other work
could use. The loop is the only reader of this rule.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.labels import priority_label

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.core.board import BoardIssue

#: The failed attempts after which an issue gives way to others.
GIVE_WAY_AFTER = 2


def give_way_order(ids: Sequence[str], failures: Mapping[str, int]) -> list[str]:
    """Keep the order of `ids`, moving those failed twice or more to the end."""
    moving = [key for key in ids if failures.get(key, 0) < GIVE_WAY_AFTER]
    stuck = [key for key in ids if failures.get(key, 0) >= GIVE_WAY_AFTER]
    return moving + stuck


def _band(issue: BoardIssue) -> int:
    label = priority_label(issue.labels)
    return int(label.removeprefix("prio:")) if label is not None else 9


def give_way(
    chosen: BoardIssue | None,
    candidates: Sequence[BoardIssue],
    failures: Mapping[str, int],
    choose: Callable[[list[BoardIssue]], BoardIssue | None],
) -> BoardIssue | None:
    """Let a pick that failed twice give way to a ready issue of the same priority or better."""
    if chosen is None or failures.get(chosen.external_id, 0) < GIVE_WAY_AFTER:
        return chosen
    moving = [issue for issue in candidates if failures.get(issue.external_id, 0) < GIVE_WAY_AFTER]
    other = choose(moving) if moving else None
    if other is None or _band(other) > _band(chosen):
        return chosen
    return other


__all__ = ["GIVE_WAY_AFTER", "give_way", "give_way_order"]
