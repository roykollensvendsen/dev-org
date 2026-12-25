"""Reach and propagation cost in the quality document, and the coupling grade they give (issue #4150)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.quality import measure as quality
from dev_org.core.quality import propagation

if TYPE_CHECKING:
    from pathlib import Path

#: a leans on b, b on c, d on c; e stands alone.
FIVE = {
    "a.py": "from dev_org import b\n",
    "b.py": "from dev_org import c\n",
    "c.py": "x = 1\n",
    "d.py": "from dev_org import c\n",
    "e.py": "y = 2\n",
}


def _measure(tmp_path: Path, files: dict[str, str]) -> dict[str, Any]:
    root = tmp_path / "dev_org"
    root.mkdir()
    for name, text in files.items():
        (root / name).write_text(text)
    return quality.measure(root, adapter=PythonAdapter())


def test_a_five_module_graph_gives_each_reach_and_the_propagation_cost(tmp_path: Path) -> None:
    doc = _measure(tmp_path, FIVE)
    reach = {m["module"]: m["reach"] for m in doc["modules"]}
    assert reach == {"a": 2, "b": 1, "c": 0, "d": 1, "e": 0}
    # each module counts itself: (3 + 2 + 1 + 2 + 1) / 25
    assert doc["system"]["propagation_cost"] == 36.0
    # with no profile layers the imports stack them: c and e, then b and d, then a
    layers = [layer["propagation_cost"] for layer in doc["layers"]]
    assert layers == [20.0, 40.0, 60.0]


def test_the_propagation_cost_counts_a_cycle_once_and_leaves_out_an_empty_tree() -> None:
    graph = {"a": {"b"}, "b": {"a"}}
    assert propagation.reach(graph, ["a", "b"]) == {"a": 1, "b": 1}
    assert propagation.cost([1, 1], 2) == 100.0
    assert propagation.cost([], 0) is None


def test_the_system_coupling_grade_comes_from_propagation_cost(tmp_path: Path) -> None:
    alone = {f"m{i}.py": f"v = {i}\n" for i in range(40)}
    doc = _measure(tmp_path, alone)
    assert doc["system"]["propagation_cost"] == 2.5
    assert doc["system"]["grades"]["coupling"] == "A"


def test_an_import_cycle_caps_the_coupling_grade_at_d(tmp_path: Path) -> None:
    files = {f"m{i}.py": f"v = {i}\n" for i in range(38)}
    files |= {"p.py": "from dev_org import q\n", "q.py": "from dev_org import p\n"}
    doc = _measure(tmp_path, files)
    assert doc["system"]["propagation_cost"] == 2.62  # (38 + 2 + 2) / 1600
    assert doc["system"]["grades"]["coupling"] == "D"


def test_the_cap_keeps_a_worse_letter() -> None:
    assert propagation.capped("E", 1) == "E"
    assert propagation.capped("A", 0) == "A"
