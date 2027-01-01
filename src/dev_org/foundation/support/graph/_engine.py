"""The one file that imports ``networkx``; only the folder's front uses it.

Its answers come in whatever order ``networkx`` gives. The front puts them in
a fixed order. To change the package behind the library, rewrite this file.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import networkx as nx

if TYPE_CHECKING:
    from collections.abc import Hashable, Iterable, Iterator, Mapping


class Engine[N: Hashable]:
    """One graph as ``networkx`` holds it."""

    def __init__(self, arrows: Mapping[N, tuple[N, ...]]) -> None:
        """Copy the nodes and arrows; every target must also be a node."""
        self._links: nx.DiGraph[N] = nx.DiGraph()
        self._links.add_nodes_from(arrows)
        self._links.add_edges_from((a, b) for a, targets in arrows.items() for b in targets)

    def rings(self) -> Iterable[set[N]]:
        """The nodes in groups that reach each other; a node in no cycle is alone."""
        return nx.strongly_connected_components(self._links)

    def rings_from_below(self) -> Iterator[tuple[set[N], list[N]]]:
        """Each such group after those it depends on, with one node of each it points at."""
        groups = nx.condensation(self._links)
        for group in reversed(list(nx.topological_sort(groups))):
            below = [next(iter(groups.nodes[target]["members"])) for target in groups[group]]
            yield groups.nodes[group]["members"], below

    def path(self, a: N, b: N) -> list[N] | None:
        """The shortest path from ``a`` to ``b``, both included, or None."""
        try:
            return nx.shortest_path(self._links, a, b)
        except nx.NetworkXNoPath:
            return None

    def postorder(self) -> Iterable[N]:
        """Every node after the nodes it points at, when there is no cycle."""
        return nx.dfs_postorder_nodes(self._links)

    def below(self, node: N) -> set[N]:
        """All that ``node`` reaches."""
        return nx.descendants(self._links, node)

    def above(self, node: N) -> set[N]:
        """All that reaches ``node``."""
        return nx.ancestors(self._links, node)

    def connected(self) -> Iterable[set[N]]:
        """The groups with no arrow between them, whichever way arrows point."""
        return nx.weakly_connected_components(self._links)
