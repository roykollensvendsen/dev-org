"""The quality document counts imports between layers, for the Layers & cycles grid (issue #1700)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality

if TYPE_CHECKING:
    from pathlib import Path

FILES = {
    "low.py": "X = 1\n",
    "mid.py": "from dev_org import low\n",
    "top.py": "from dev_org import mid, low\n",
}


def test_the_document_counts_imports_between_layers_and_those_up_the_layers(tmp_path: Path) -> None:
    root = tmp_path / "dev_org"
    root.mkdir()
    for name, text in FILES.items():
        (root / name).write_text(text)
    doc = quality.measure(root, adapter=PythonAdapter())
    layer_of = {m["module"]: m["layer"] for m in doc["modules"]}
    edges = {(e["from"], e["to"]): e["imports"] for e in doc["layer_edges"]}
    assert all(a != b for a, b in edges)
    assert sum(edges.values()) == sum(
        1 for a, b in [("mid", "low"), ("top", "mid"), ("top", "low")] if layer_of[a] != layer_of[b]
    )
    assert sum(u["imports"] for u in doc["upward"]) == doc["system"]["upward_imports"]
