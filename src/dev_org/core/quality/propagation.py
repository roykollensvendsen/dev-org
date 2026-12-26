"""How far a change can spread through the imports: reach and propagation cost (issue #4150).

A module's reach is how many other modules it depends on, directly or
through others: a change in any of them may reach it. Propagation cost is
MacCormack, Rusnak and Baldwin (2006): the mean share of all modules a
module depends on, itself included, in percent. A pass-through module adds a
hop but no reach, so moving imports around cannot lower it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.graph import Digraph

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: The field of a module row, and of the layer and system rows.
REACH = "reach"
COST = "propagation_cost"


def reach(adjacency: Mapping[str, Iterable[str]], modules: Iterable[str]) -> dict[str, int]:
    """Each module's count of the other modules it depends on, directly or not."""
    wanted = list(modules)
    counts = Digraph.of({**dict.fromkeys(wanted, ()), **adjacency}).reach_counts()
    return {m: counts[m] for m in wanted}


def measured(reaches: Mapping[str, int], blind: set[str]) -> dict[str, int | None]:
    """The reach a module row shows: None for a module whose imports were not read."""
    return {m: None if m in blind else r for m, r in reaches.items()}


def cost(reaches: Iterable[int], total: int) -> float | None:
    """The mean share, in percent, of ``total`` modules each of ``reaches`` depends on, itself included."""
    items = list(reaches)
    if not items or total <= 0:
        return None
    return round(100 * sum(r + 1 for r in items) / (len(items) * total), 2)


def capped(letter: str, breaks: int) -> str:
    """The coupling letter, no better than D while any upward import or import cycle is left."""
    return max(letter, "D") if breaks else letter
