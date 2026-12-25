"""Name the one item that blocks the most waiting issues (issues #3695 and #3954, epic #3611).

A ``flow.idle`` record groups the skip reasons of its waiting issues by the
item they wait on. Relief acts on one item at a time, so the watch first
picks the item that the most waiting issues wait on: an issue (``#N``), a
pull request (``PR #N``), or the split proposal of an issue that keeps
failing, which the idle watch hands in as a group's ``proposal``. A group
whose reason names no item is never picked. A tie goes to the oldest wait,
the item with the lowest number, since issues and pull requests share one
sequence, and the record lists the items it beat as ``tied`` (issue #4086).
This reads only the groups; it imports nothing.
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


def _named(group: Mapping[str, object]) -> tuple[str, str]:
    """The item a group waits on and its kind: a failing proposal first, then its own item."""
    proposal = str(group.get("proposal") or "")
    if _number(proposal) is not None:
        return proposal, "proposal"
    item = str(group.get("item") or "")
    return item, "pull request" if item.startswith("PR ") else "issue"


def top_blocker(groups: Iterable[Mapping[str, object]]) -> dict[str, object] | None:
    """The item most waiting issues wait on, with its kind, how many and which, or None."""
    held: dict[str, tuple[str, list[str]]] = {}
    for group in groups:
        item, kind = _named(group)
        if _number(item) is not None:
            held.setdefault(item, (kind, []))[1].extend(_issues(group))
    if not held:
        return None
    item = min(held, key=lambda name: (-len(held[name][1]), _number(name)))
    kind, issues = held[item]
    top: dict[str, object] = {"item": item, "kind": kind, "count": len(issues), "issues": issues}
    tied = _tied(held, item)
    if tied:
        top["tied"] = tied
    return top


def _tied(held: Mapping[str, tuple[str, list[str]]], item: str) -> list[str]:
    """The other items that hold as many issues as the named one, the older wait first (issue #4086)."""
    count = len(held[item][1])
    others = [name for name in held if name != item and len(held[name][1]) == count]
    return sorted(others, key=lambda name: _number(name) or 0)


__all__ = ["top_blocker"]
