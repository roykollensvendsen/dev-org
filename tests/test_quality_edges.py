"""The import edges ranked by how much their removal alone lowers propagation cost (issue #4205)."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from dev_org.agents.quality_python import PythonAdapter
from dev_org.commands import quality as quality_command
from dev_org.core.quality import edges

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

# A chain a -> b -> c -> d -> e -> f -> g, and a shortcut a -> c.
_IMPORTS = {
    "a": ["b", "c"],
    "b": ["c"],
    "c": ["d"],
    "d": ["e"],
    "e": ["f"],
    "f": ["g"],
    "g": [],
}


def _tree(tmp_path: Path) -> Path:
    root = tmp_path / "src" / "dev_org"
    root.mkdir(parents=True)
    for module, targets in _IMPORTS.items():
        lines = [f"from dev_org.{t} import {t}_helper\n" for t in targets]
        (root / f"{module}.py").write_text("".join(lines) + f"def {module}_helper():\n    return 1\n")
    return root


def test_seven_module_graph_ranks_edges_by_gain(tmp_path: Path) -> None:
    found = edges.costliest(_tree(tmp_path), 7, adapter=PythonAdapter())
    assert [(e.importer, e.imported, e.gain) for e in found] == [
        ("c", "d", 24.49),
        ("d", "e", 24.49),
        ("e", "f", 20.41),
        ("f", "g", 12.24),
        ("b", "c", 10.2),
        ("a", "b", 2.04),
        ("a", "c", 0.0),
    ]
    assert found[0].names == ("d_helper",)
    assert found[0].line() == "24.49  c -> d  (d_helper)"


def test_quality_edges_prints_the_top_n(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _tree(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert quality_command.quality_command(argparse.Namespace(edges="2")) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == ["24.49  c -> d  (d_helper)", "24.49  d -> e  (e_helper)"]
