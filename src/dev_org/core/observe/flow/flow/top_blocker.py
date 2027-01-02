"""Name the one item that blocks the most waiting issues (issues #3695, #3954 and #4587, epic #3611).

A ``flow.idle`` record groups the skip reasons of its waiting issues by the
item they wait on. Relief acts on one item at a time, so the watch first
picks the item that the most waiting issues wait on: an issue (``#N``), a
pull request (``PR #N``), or the split proposal of an issue that keeps
failing, which the idle watch hands in as a group's ``proposal``. A group
whose reason names no item is never picked. A tie goes to the oldest wait,
the item with the lowest number, since issues and pull requests share one
sequence, and the record lists the items it beat as ``tied`` (issue #4086).

When the picked item is itself a waiting issue, the watch follows what it
waits on until the chain ends, and names the item at the end instead
(issue #4587). That item counts every issue held behind it, directly or not,
and the record lists the items passed on the way as ``via``. A chain that
comes back on itself names nothing, so no relief acts on it.
This reads only the groups; it imports nothing.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

_ITEM = re.compile(r"(?:PR )?#(\d+)")
_ISSUE = re.compile(r"(?:GH-|#)?(\d+)")

#: Each item a group waits on, with its kind and the issues waiting on it.
Held = dict[str, tuple[str, list[str]]]


def _number(item: str) -> int | None:
    """The number of an item ``#N`` or ``PR #N``, or None for a reason that names none."""
    match = _ITEM.fullmatch(item)
    return None if match is None else int(match.group(1))


def _issue_number(issue: str) -> int | None:
    """The number of a waiting issue, written ``N``, ``#N`` or ``GH-N``."""
    match = _ISSUE.fullmatch(issue.strip())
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


def _order(held: Held, name: str) -> tuple[int, int]:
    """The most held first, then the older wait."""
    return -len(held[name][1]), _number(name) or 0


def top_blocker(groups: Iterable[Mapping[str, object]]) -> dict[str, object] | None:
    """The item most waiting issues wait on, followed to the end of its chain, or None."""
    held: Held = {}
    for group in groups:
        item, kind = _named(group)
        if _number(item) is not None:
            held.setdefault(item, (kind, []))[1].extend(_issues(group))
    if not held:
        return None
    first = min(held, key=lambda name: _order(held, name))
    chain = _chain(held, first)
    if chain is None:
        return None
    item = chain[-1]
    issues = _behind(held, item)
    top: dict[str, object] = {"item": item, "kind": held[item][0], "count": len(issues), "issues": issues}
    if len(chain) > 1:
        top["via"] = chain[:-1]
    tied = _tied(held, first)
    if tied:
        top["tied"] = tied
    return top


def _waited_on(held: Held, item: str) -> str | None:
    """The item that the issue ``item`` itself waits on, the most held first, or None."""
    if held[item][0] != "issue":
        return None
    number = _number(item)
    waits = [name for name, (_, issues) in held.items() if number in map(_issue_number, issues)]
    return min(waits, key=lambda name: _order(held, name)) if waits else None


def _chain(held: Held, item: str) -> list[str] | None:
    """The items from ``item`` to the end of what it waits on, or None when the chain is a circle."""
    chain = [item]
    following = _waited_on(held, item)
    while following is not None:
        if following in chain:
            return None
        chain.append(following)
        following = _waited_on(held, following)
    return chain


def _behind(held: Held, item: str) -> list[str]:
    """Every issue held behind ``item``, directly or through the issues waiting on it, once each."""
    seen: list[str] = []
    todo = list(held[item][1])
    while todo:
        issue = todo.pop(0)
        if issue in seen:
            continue
        seen.append(issue)
        todo.extend(_waiting_on_issue(held, issue))
    return seen


def _waiting_on_issue(held: Held, issue: str) -> list[str]:
    """The issues that wait on the issue ``issue``."""
    number = _issue_number(issue)
    return [
        waiter
        for name, (kind, waiters) in held.items()
        if kind == "issue" and _number(name) == number
        for waiter in waiters
    ]


def _tied(held: Held, item: str) -> list[str]:
    """The other items that hold as many issues as the named one, the older wait first (issue #4086)."""
    count = len(held[item][1])
    others = [name for name in held if name != item and len(held[name][1]) == count]
    return sorted(others, key=lambda name: _number(name) or 0)


__all__ = ["top_blocker"]
