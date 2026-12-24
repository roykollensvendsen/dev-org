"""Name the one item that blocks the most waiting issues (issue #3695, epic #3611).

A ``flow.idle`` record groups the skip reasons of its waiting issues by the
item they wait on. Relief acts on one item at a time, so the watch first
picks the item that the most waiting issues wait on: an issue (``#N``) or a
pull request (``PR #N``). A group whose reason names no item is never picked.
A tie goes to the oldest item, the lowest number, since issues and pull
requests share one sequence. This reads only the groups; it imports nothing.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

_ITEM = re.compile(r"(?:PR )?#(\d+)")


def _number(item: str) -> int | None:
    """The number of an item ``#N`` or ``PR #N``, or None for a reason that names none."""
    match = _ITEM.fullmatch(item)
    return None if match is None else int(match.group(1))


def _issues(group: Mapping[str, object]) -> list[str]:
    """The waiting issues of one group, as strings."""
    issues = group.get("issues")
    return [str(issue) for issue in issues] if isinstance(issues, list) else []


def top_blocker(groups: Iterable[Mapping[str, object]]) -> dict[str, object] | None:
    """The item most waiting issues wait on, with how many and which, or None when none names one."""
    numbered = [(_number(str(group.get("item") or "")), group) for group in groups]
    named = [(number, group) for number, group in numbered if number is not None]
    if not named:
        return None
    _, best = min(named, key=lambda pair: (-len(_issues(pair[1])), pair[0]))
    issues = _issues(best)
    return {"item": str(best["item"]), "count": len(issues), "issues": issues}


__all__ = ["top_blocker"]
