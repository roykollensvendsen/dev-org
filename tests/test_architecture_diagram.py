"""The layer and import diagram is written from the code and kept current (issue #4141)."""

from __future__ import annotations

import importlib.util
import pathlib
from typing import TYPE_CHECKING

from dev_org.core.quality import diagram

if TYPE_CHECKING:
    from types import ModuleType

ROOT = pathlib.Path(__file__).resolve().parent.parent
SYSTEM_DIAGRAMS = ROOT / "docs" / "architecture" / "system-diagrams.md"


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("layer_diagram", ROOT / "scripts" / "layer_diagram.py")
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _doc() -> dict[str, object]:
    modules = [
        {"module": "state", "layer": "state"},
        {"module": "core.a", "layer": "core"},
        {"module": "core.b", "layer": "core"},
        {"module": "tui", "layer": "tui"},
    ]
    layers = [
        {"layer": "state", "rank": 0},
        {"layer": "core", "rank": 3},
        {"layer": "tui", "rank": 5},
    ]
    breaks = [{"from": "state", "to": "tui", "imports": 1}]
    return {"modules": modules, "layers": layers, "path_breaks": breaks, "sdp": []}


def test_the_diagram_draws_layers_packages_and_a_rule_break_apart() -> None:
    edges = {("core.a", "state"): 3, ("core.b", "state"): 1, ("state", "tui"): 1, ("core.a", "core.b"): 2}
    page = diagram.render(_doc(), edges, diagram.STAMP.format(commit="abc1234", date="2026-12-25"))
    assert 'subgraph r3["Layer 3: core"]' in page
    assert 'n_core_core["core"]' in page
    assert "n_core_core -->|4| n_state_state" in page
    assert "n_state_state -.->|1| n_tui_tui" in page
    assert f"linkStyle 1 {diagram.BROKEN_STYLE}" in page


def test_the_diagram_names_its_commit_date_and_rule_breaking_edges() -> None:
    edges = {("core.a", "state"): 3, ("state", "tui"): 1}
    page = diagram.render(_doc(), edges, diagram.STAMP.format(commit="abc1234", date="2026-12-25"))
    assert "Made from commit abc1234 on 2026-12-25." in page
    assert "Rule-breaking edges: 1 of 2 package edges (1 module pairs break a rule)." in page
    assert diagram.body(page) == diagram.body(page.replace("abc1234", "fff0000"))


def test_the_committed_layer_diagram_matches_the_code_and_is_linked() -> None:
    script = _script()
    assert "(layers-and-imports.md)" in SYSTEM_DIAGRAMS.read_text()
    assert script.current(), f"the layer diagram is out of date: run `{script.REWRITE}`"
