# ruff: noqa: EM101, INP001, PLR2004, S101, S311, TRY003 - a prototype, not for main
"""Compare the prototype library with slow, obvious answers on random graphs.

``uv run python example/graph-prototype/check_digraph.py``
"""

from __future__ import annotations

import random
import sys

from digraph import CycleError, Digraph


def closure(graph: Digraph[int]) -> dict[int, set[int]]:
    """What each node reaches in one step or more, by repeating until nothing is added."""
    out = {n: set(ts) for n, ts in graph.arrows.items()}
    while True:
        wider = {n: ts.union(*(out[t] for t in ts)) for n, ts in out.items()}
        if wider == out:
            return out
        out = wider


def check(graph: Digraph[int]) -> bool:
    """Every answer for one graph; returns whether it had a cycle."""
    far = closure(graph)
    ring = {n for n in far if n in far[n]}
    assert {n for c in graph.cycles() for n in c} == ring
    assert all(set(c) == {m for m in far if m in far[c[0]] and c[0] in far[m]} for c in graph.cycles())
    assert all(graph.reach(n) == far[n] - {n} for n in far)
    assert graph.reach_counts() == {n: len(far[n] - {n}) for n in far}
    assert set(graph.flipped().flipped().edges()) == set(graph.edges())
    if ring:
        try:
            graph.order()
        except CycleError:
            return True
        raise AssertionError("a graph with a cycle got an order")
    place = {n: i for i, n in enumerate(graph.order())}
    level = graph.levels()
    assert all(place[b] < place[a] and level[b] < level[a] for a, b in graph.edges())
    for a, b in graph.edges():
        assert ((a, b) in graph.redundant()) == (closure(graph.without_edge(a, b)) == far)
        assert bool(graph.merged({b: a}).cycles()) == ((a, b) in graph.redundant())
    return False


def main() -> None:
    """Try 2000 small random graphs and one very long chain."""
    pick = random.Random(1)
    rings = 0
    for _ in range(2000):
        n = pick.randint(1, 8)
        chance = pick.choice((0.1, 0.2, 0.4))
        up = pick.random() < 0.5
        rings += check(
            Digraph.of(
                {a: [b for b in range(n) if (b < a or not up) and pick.random() < chance] for a in range(n)}
            )
        )
    chain = Digraph.of({n: (n + 1,) for n in range(50_000)})
    assert chain.order()[0] == 50_000
    sys.stdout.write(f"2000 graphs agree, {rings} of them with a cycle; a chain of 50001 nodes is ordered\n")


if __name__ == "__main__":
    main()
