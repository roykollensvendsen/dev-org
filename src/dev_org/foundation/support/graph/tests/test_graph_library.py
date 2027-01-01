"""The graph library's answers, asked only through its front (docs/design/graph-library.md)."""

from __future__ import annotations

import ast
import random
import subprocess
import sys
from itertools import pairwise
from pathlib import Path

import pytest

from dev_org.foundation.support.graph import CycleError, Digraph, UnknownNodeError, UnplacedArrowError

SRC = Path(__file__).resolve().parents[6] / "src" / "dev_org"
DIAMOND = Digraph.of({"top": ["left", "right"], "left": ["base"], "right": ["base"]})


def closure(graph: Digraph[int]) -> dict[int, set[int]]:
    """What each node reaches in one step or more: the slow, obvious way."""
    out = {node: set(targets) for node, targets in graph.arrows.items()}
    while True:
        wider = {node: targets.union(*(out[t] for t in targets)) for node, targets in out.items()}
        if wider == out:
            return out
        out = wider


def random_graphs(count: int) -> list[Digraph[int]]:
    """Small graphs, about a third of them with a cycle, the same ones every run."""
    pick = random.Random(1)  # noqa: S311 - made-up graphs, not secrets
    out = []
    for _ in range(count):
        size, chance, acyclic = pick.randint(1, 8), pick.choice((0.1, 0.2, 0.4)), pick.random() < 0.5
        out.append(
            Digraph.of(
                {
                    a: [b for b in range(size) if (b < a or not acyclic) and pick.random() < chance]
                    for a in range(size)
                }
            )
        )
    return out


GRAPHS = random_graphs(400)


def test_an_empty_graph_has_an_answer_to_every_question():
    empty: Digraph[int] = Digraph.of({})
    assert empty.cycles() == []
    assert empty.order() == ()
    assert empty.levels() == {}
    assert empty.reach_counts() == {}
    assert empty.connected_groups() == []


def test_a_diamond_is_ordered_from_its_base_and_counts_the_base_once():
    assert DIAMOND.order() == ("base", "left", "right", "top")
    assert DIAMOND.levels() == {"top": 2, "left": 1, "right": 1, "base": 0}
    assert DIAMOND.reach("top") == ("left", "right", "base")
    assert DIAMOND.reached_by("base") == ("top", "left", "right")
    assert DIAMOND.reach_counts() == {"top": 3, "left": 1, "right": 1, "base": 0}


def test_a_new_arrow_names_the_ring_it_would_close():
    assert DIAMOND.closing_cycle("base", "top") == ("base", "top", "left", "base")
    assert DIAMOND.closing_cycle("left", "right") is None
    assert DIAMOND.closing_cycle("top", "top") == ("top", "top")


def test_a_cycle_is_an_answer_but_refuses_an_order_and_is_named():
    ring = Digraph.of({1: [2], 2: [3], 3: [1], 4: [1], 5: [5]})
    assert ring.cycles() == [(1, 2, 3), (5,)]
    assert ring.levels() == {1: 0, 2: 0, 3: 0, 4: 1, 5: 0}
    with pytest.raises(CycleError, match="1 -> 2 -> 3 -> 1") as caught:
        ring.order()
    assert caught.value.ring == (1, 2, 3, 1)


def test_a_node_the_graph_does_not_have_is_named():
    for ask in (DIAMOND.reach, DIAMOND.reached_by, lambda n: DIAMOND.closing_cycle("top", n)):
        with pytest.raises(UnknownNodeError, match="cellar"):
            ask("cellar")


def test_groups_with_no_arrow_between_them_come_in_first_named_order():
    graph = Digraph.of({"d": [], "a": ["b"], "c": ["b"]})
    assert graph.connected_groups() == [("d",), ("a", "c", "b")]


def test_cycles_match_the_obvious_way_on_random_graphs():
    assert any(graph.cycles() for graph in GRAPHS)
    for graph in GRAPHS:
        far = closure(graph)
        expected = {tuple(m for m in far if m in far[n] and n in far[m]) for n in far if n in far[n]}
        assert set(graph.cycles()) == expected


def test_reach_matches_the_obvious_way_on_random_graphs():
    for graph in GRAPHS:
        far = closure(graph)
        assert {n: set(graph.reach(n)) for n in far} == {n: far[n] - {n} for n in far}
        assert {n: set(graph.reached_by(n)) for n in far} == {
            n: {m for m in far if n in far[m]} - {n} for n in far
        }
        assert graph.reach_counts() == {n: len(far[n] - {n}) for n in far}


def test_order_and_levels_put_each_node_above_what_it_depends_on():
    for graph in GRAPHS:
        level = graph.levels()
        ring_of = {n: ring for ring in graph.cycles() for n in ring}
        for a, targets in graph.arrows.items():
            below = [level[t] for t in targets if t not in ring_of.get(a, ())]
            assert all(level[a] > n for n in below)
            if a not in ring_of:
                assert level[a] == max(below, default=-1) + 1
        if not ring_of:
            place = {n: i for i, n in enumerate(graph.order())}
            assert len(place) == len(graph.arrows)
            assert all(place[t] < place[a] for a, targets in graph.arrows.items() for t in targets)


def test_a_new_arrow_closes_a_ring_exactly_when_the_way_back_exists():
    for graph in GRAPHS:
        far = closure(graph)
        for a in far:
            for b in far:
                ring = graph.closing_cycle(a, b)
                assert (ring is not None) == (a == b or a in far[b])
                if ring is not None:
                    assert ring[:2] == (a, b)
                    assert ring[-1] == a
                    assert all(y in graph.arrows[x] for x, y in pairwise(ring[1:]))


def test_a_long_chain_needs_no_deep_recursion():
    chain = Digraph.of({n: [n + 1] for n in range(5000)})
    assert chain.order()[0] == 5000
    assert chain.levels()[0] == 5000
    assert chain.reach_counts()[0] == 5000


def networkx_importers(root: Path) -> list[str]:
    """The files under ``root``, the library's own engine file left out, that import networkx."""
    out = []
    for path in sorted(root.rglob("*.py")):
        if path == root / "foundation" / "support" / "graph" / "_engine.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
            names += [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            if any(name.split(".")[0] == "networkx" for name in names):
                out.append(path.relative_to(root).as_posix())
    return out


def test_only_the_engine_file_imports_networkx():
    assert networkx_importers(SRC) == []


def test_the_networkx_rule_catches_an_import_elsewhere(tmp_path: Path):
    for folder in ("foundation/support/graph", "core"):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "_engine.py").write_text("from networkx.algorithms import dag\n")
    assert networkx_importers(tmp_path) == ["core/_engine.py"]


def test_networkx_is_loaded_at_the_first_question_and_not_before():
    code = (
        "import sys; from dev_org.foundation.support.graph import Digraph; g = Digraph.of({1: [2]}); "
        "before = 'networkx' in sys.modules; g.order(); print(before, 'networkx' in sys.modules)"
    )
    ran = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert ran.stdout.split() == ["False", "True"]


def test_the_library_uses_no_other_part_of_dev_org():
    named = set()
    for path in (SRC / "foundation" / "support" / "graph").rglob("*.py"):
        if "tests" in path.relative_to(SRC / "foundation" / "support" / "graph").parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            named |= {a.name for a in node.names} if isinstance(node, ast.Import) else set()
            named |= {"." * node.level + (node.module or "")} if isinstance(node, ast.ImportFrom) else set()
    assert {n for n in named if n.startswith((".", "dev_org"))} == {
        "dev_org.foundation.support.graph._engine"
    }


def test_each_change_gives_a_new_graph_and_leaves_the_first_unchanged():
    first = Digraph.of({"a": ["b", "c"], "b": ["c"], "d": ["a"]})
    before = dict(first.arrows)
    assert first.without_edge("a", "b").arrows == {"a": ("c",), "b": ("c",), "c": (), "d": ("a",)}
    assert first.with_edge("c", "e").arrows["c"] == ("e",)
    assert first.merged("a", "b", "ab").arrows == {"ab": ("c",), "c": (), "d": ("ab",)}
    parts = first.split("a", {"a1": ["b", "d"], "a2": ["c"]})
    assert parts.arrows == {"a1": ("b",), "a2": ("c",), "b": ("c",), "c": (), "d": ("a1",)}
    assert first.arrows == before


def test_a_split_that_leaves_an_arrow_without_a_half_names_it():
    graph = Digraph.of({"a": ["b", "c"], "d": ["a"]})
    with pytest.raises(UnplacedArrowError, match="d -> a") as caught:
        graph.split("a", {"a1": ["b"], "a2": ["c"]})
    assert caught.value.arrow == ("d", "a")
