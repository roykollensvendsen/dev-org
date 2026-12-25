# ruff: noqa: E501, INP001, PLR2004 - a prototype, not for main
"""The code area: modules and imports on top of the general graph (prototype).

Run from the repository root: ``uv run python example/graph-prototype/code_area.py``.
Reads the source; changes no file.
"""

from __future__ import annotations

import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from digraph import Digraph

from dev_org.core.quality import measure, propagation
from dev_org.core.quality.profile import CLEAN
from dev_org.quality_reading import adapter_for


def cost(graph: Digraph[str]) -> float:
    """Propagation cost: the mean share of all modules one module depends on, itself included."""
    counts = graph.reach_counts()
    return 100 * sum(c + 1 for c in counts.values()) / len(counts) ** 2


@dataclass(frozen=True)
class Outcome:
    """What a named change to the code would do."""

    graph: Digraph[str]
    before: float
    after: float
    new_cycles: list[tuple[str, ...]]

    @property
    def gain(self) -> float:
        """Points of propagation cost saved."""
        return self.before - self.after


def _outcome(old: Digraph[str], new: Digraph[str]) -> Outcome:
    known = {frozenset(c) for c in old.cycles()}
    return Outcome(new, cost(old), cost(new), [c for c in new.cycles() if frozenset(c) not in known])


def cut(graph: Digraph[str], a: str, b: str) -> Outcome:
    """Cut the import of ``b`` in ``a``."""
    return _outcome(graph, graph.without_edge(a, b))


def join(graph: Digraph[str], a: str, b: str) -> Outcome:
    """Join module ``b`` into module ``a``."""
    return _outcome(graph, graph.merged({b: a}))


def lift_out(graph: Digraph[str], module: str, callers: set[str]) -> Outcome:
    """Best case for dividing ``module``: what ``callers`` use moves to a new module with no imports."""
    leaf = f"{module}*"
    every = {a for a, b in graph.edges() if b == module}
    return _outcome(
        graph,
        graph.split(
            module,
            {module: (*graph.arrows[module], leaf), leaf: ()},
            {a: (leaf,) if a in callers else (module,) for a in every},
        ),
    )


def read(root: Path) -> tuple[Digraph[str], dict[tuple[str, str], set[str]]]:
    """The import graph of ``root`` and the names that cross each arrow."""
    adapter = adapter_for(root.parent.parent)
    imports: dict[str, list[str]] = defaultdict(list)
    for path in adapter.files(root):
        imports[measure.module_of(path.relative_to(root), CLEAN)].extend(
            adapter.read(root, path).imports or ()
        )
    names: dict[tuple[str, str], set[str]] = defaultdict(set)
    for module, taken in imports.items():
        for name in taken:
            target = measure.target_module(name, set(imports), CLEAN)
            if target and target != module:
                names[(module, target)].add(
                    name.removeprefix(target.removesuffix(".__init__")).lstrip(".") or "*"
                )
    return Digraph.of({m: sorted(b for a, b in names if a == m) for m in sorted(imports)}), names


def greedy(graph: Digraph[str], steps: int) -> list[tuple[str, str, float, float]]:
    """The best cut, taken, then the best cut of what is left, and so on."""
    out = []
    for _ in range(steps):
        now = cost(graph)
        found = {(a, b): now - cost(graph.without_edge(a, b)) for a, b in graph.edges()}
        a, b = max(found, key=lambda e: found[e])
        graph = graph.without_edge(a, b)
        out.append((a, b, found[(a, b)], cost(graph)))
    return out


def main() -> None:
    """Compare with today's measures, then try each kind of change on dev-org's own code."""
    graph, names = read(Path("src/dev_org").resolve())
    plain = {a: set(ts) for a, ts in graph.arrows.items()}
    say = sys.stdout.write
    say(
        f"{len(graph.arrows)} modules, {len(graph.edges())} arrows, {len(graph.redundant())} of them redundant\n"
    )

    say("\nSame answers as today's code\n")
    old = propagation.cost(propagation.reach(plain, plain).values(), len(plain))
    say(f"  propagation cost  today {old}  library {cost(graph):.2f}\n")
    say(f"  cycles            today {len(measure.cycles(plain))}  library {len(graph.cycles())}\n")
    say(
        f"  levels equal      {measure.derived_levels(set(plain), plain) == graph.levels()}"
        f"  (deepest {max(graph.levels().values())})\n"
    )

    start = time.perf_counter()
    now = cost(graph)
    single = sorted(((now - cost(graph.without_edge(a, b)), a, b) for a, b in graph.edges()), reverse=True)
    say(f"\nCut one import: every one tried in {time.perf_counter() - start:.1f} s\n")
    for gain, a, b in single[:8]:
        say(f"  {gain:5.2f}  {a} -> {b}  ({', '.join(sorted(names[(a, b)]))})\n")
    say(f"  cuts that save under 0.01 points: {sum(g < 0.01 for g, _, _ in single)} of {len(single)}\n")

    say("\nCut in turn, measuring again after each\n")
    for a, b, gain, after in greedy(graph, 8):
        say(f"  {gain:5.2f}  {a} -> {b}  now {after:.2f}\n")
    say(f"  the 8 best single gains added up: {sum(g for g, _, _ in single[:8]):.2f}\n")

    say("\nDivide a module, best case (what its callers use has no imports of its own)\n")
    flipped = graph.flipped()
    divided = sorted(
        ((lift_out(graph, m, set(flipped.arrows[m])).gain, m) for m in graph.arrows), reverse=True
    )
    for gain, m in divided[:8]:
        say(f"  {gain:5.2f}  {m}  ({len(flipped.arrows[m])} callers, {len(graph.arrows[m])} imports)\n")

    say("\nJoin two modules\n")
    joined = [bool(join(graph, a, b).new_cycles) for a, b in graph.edges()]
    say(f"  {sum(joined)} of {len(joined)} joins of importer and imported would make a cycle\n")
    two = Digraph.of({"a": ("b",), "b": (), "c": ()})
    say(
        f"  a -> b, and c alone: cost {cost(two):.1f}, with a and b joined {cost(two.merged({'b': 'a'})):.1f}\n"
    )


if __name__ == "__main__":
    main()
