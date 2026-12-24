"""Rank the items an idle spell's waiting issues wait on, and name the top one (issue #3774, epic #3611).

Each group of a ``flow.idle`` record is one item and the issues waiting on it.
An item is an issue (``#N``), a pull request (``PR #N``), or a human decision
(a reason that asks for one). A group whose reason names none of these is not
a shared item and is never named. The item with the most waiting issues wins;
a tie goes to the item that has waited longest: the earliest ``waiting_since``
the idle watch noted, then the lowest number, since issues and pull requests
share one sequence and a lower number is older. This reads only the groups.
"""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

ISSUE = "issue"
PULL_REQUEST = "pull request"
DECISION = "decision"

_PR = re.compile(r"PR #(\d+)")
_ISSUE = re.compile(r"#(\d+)")
_DECISION = re.compile(r"\bdecision\b", re.IGNORECASE)


def item_kind(item: str) -> str | None:
    """The kind of item a group waits on, or None when it names no shared item."""
    if _PR.fullmatch(item):
        return PULL_REQUEST
    if _ISSUE.fullmatch(item):
        return ISSUE
    return DECISION if _DECISION.search(item) else None


def _issues(group: Mapping[str, object]) -> list[str]:
    """The waiting issues of one group, as strings."""
    issues = group.get("issues")
    return [str(issue) for issue in issues] if isinstance(issues, list) else []


def _number(item: str) -> float:
    """The item's number, or infinity for a decision, which has none."""
    match = _ISSUE.search(item)
    return math.inf if match is None else int(match.group(1))


def _since(group: Mapping[str, object]) -> float:
    """When the idle watch first saw the item waited on, or infinity when it did not note it."""
    since = group.get("waiting_since")
    return float(since) if isinstance(since, int | float) else math.inf


def _rank_key(group: Mapping[str, object]) -> tuple[int, float, float]:
    """Most waiting issues first, then the longest wait, then the oldest number."""
    item = str(group.get("item") or "")
    return (-len(_issues(group)), _since(group), _number(item))


def rank_top_blocker(groups: Iterable[Mapping[str, object]]) -> dict[str, object] | None:
    """The item most waiting issues wait on: its kind, count and issues, or None when none is shared."""
    named = [group for group in groups if item_kind(str(group.get("item") or "")) is not None]
    if not named:
        return None
    best = min(named, key=_rank_key)
    item = str(best["item"])
    issues = _issues(best)
    return {"item": item, "kind": item_kind(item), "count": len(issues), "issues": issues}


__all__ = ["DECISION", "ISSUE", "PULL_REQUEST", "item_kind", "rank_top_blocker"]
