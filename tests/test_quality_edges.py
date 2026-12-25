"""The import edges whose removal alone lowers propagation cost most (issue #4205)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.quality import edges

if TYPE_CHECKING:
    from pathlib import Path

# Seven modules: a chain top -> mid -> base -> helper -> leaf, with side and lone.
# Each chain edge costs four reaches of 49 (8.16 points); mid -> leaf costs none,
# since helper still leads there; ties are ordered by name.
FILES = {
    "top.py": "from dev_org.mid import run\nfrom dev_org.side import tidy\n",
    "mid.py": "from dev_org.base import helper\nfrom dev_org.leaf import part\n",
    "base.py": "from dev_org.helper import one\nfrom dev_org.helper import two\n",
    "helper.py": "from dev_org.leaf import part\n",
    "leaf.py": "X = 1\n",
    "side.py": "Y = 1\n",
    "lone.py": "Z = 1\n",
}


def _tree(tmp_path: Path) -> Path:
    root = tmp_path / "dev_org"
    root.mkdir()
    for name, text in FILES.items():
        (root / name).write_text(text)
    return root


def test_edges_are_ranked_by_the_cost_their_removal_saves(tmp_path: Path) -> None:
    rows = edges.costly(_tree(tmp_path), 6, adapter=PythonAdapter())
    order = [(r["importer"], r["imported"], r["gain"]) for r in rows]
    assert order == [
        ("base", "helper", 8.16),
        ("mid", "base", 8.16),
        ("top", "mid", 8.16),
        ("helper", "leaf", 4.08),
        ("top", "side", 2.04),
        ("mid", "leaf", 0.0),
    ]
    assert rows[0]["names"] == ["one", "two"]
    assert rows[1]["names"] == ["helper"]


def test_an_edge_is_printed_with_its_gain_modules_and_names() -> None:
    row = {"gain": 4.08, "importer": "mid", "imported": "base", "names": ["helper"]}
    assert edges.line(row) == " 4.08  mid -> base  (helper)"
