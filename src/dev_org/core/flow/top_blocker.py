"""Name the one item that blocks the most waiting issues (issue #3695, epic #3611).

A ``flow.idle`` record groups the skip reasons of its waiting issues by the
item they wait on. Relief acts on one item at a time, so the watch first
picks the item that the most waiting issues wait on. The ranking itself, with
the item's kind and the tie that goes to the longest wait, stands in
:mod:`.top_blocker_rank` (issue #3774); this is the picker the board loop
hands the idle watch.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.flow.top_blocker_rank import rank_top_blocker

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping


def top_blocker(groups: Iterable[Mapping[str, object]]) -> dict[str, object] | None:
    """The item most waiting issues wait on, with its kind, how many and which, or None."""
    return rank_top_blocker(groups)


__all__ = ["top_blocker"]
