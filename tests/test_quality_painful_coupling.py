"""The coupling grade counts a module of the zone of pain only when it also changes (issue #3652)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rich.console import Console

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import stability
from dev_org.entries.tui.quality import layers as quality_layers
from dev_org.entries.tui.quality import rows as quality_rows

if TYPE_CHECKING:
    from pathlib import Path


def _tree(tmp_path: Path) -> Path:
    """A tree whose store is concrete and leaned on by three: in the zone of pain."""
    root = tmp_path / "dev_org"
    root.mkdir()
    (root / "store.py").write_text("class Store:\n    pass\n")
    for name in ("x", "y", "z"):
        (root / f"{name}.py").write_text("from dev_org import store\n")
    return root


def _store(doc: dict[str, Any]) -> dict[str, Any]:
    return next(r for r in doc["modules"] if r["module"] == "store")


def _layer_points(doc: dict[str, Any]) -> int:
    return sum(int(layer["in_pain"]) for layer in doc["layers"])


def test_a_module_in_the_zone_of_pain_that_never_changes_adds_no_coupling(tmp_path: Path) -> None:
    doc = quality.measure(_tree(tmp_path), adapter=PythonAdapter(), changes={"store": 0, "x": 9})
    assert _store(doc)["in_pain"] is True
    assert _store(doc)["grades"]["coupling"] == "A"
    assert doc["system"]["coupling_points"] == 0
    # the zone of pain is still listed and counted in full
    assert doc["system"]["zone_of_pain"] == ["store"]
    assert _layer_points(doc) == 1


def test_a_module_in_the_zone_of_pain_that_changes_often_adds_one(tmp_path: Path) -> None:
    changes = {"store": stability.PAINFUL_CHANGES}
    doc = quality.measure(_tree(tmp_path), adapter=PythonAdapter(), changes=changes)
    assert _store(doc)["grades"]["coupling"] == "B"
    assert doc["system"]["coupling_points"] == 1


def test_without_counted_changes_the_whole_zone_of_pain_counts(tmp_path: Path) -> None:
    doc = quality.measure(_tree(tmp_path), adapter=PythonAdapter())
    assert _store(doc)["grades"]["coupling"] == "B"
    assert doc["system"]["coupling_points"] == 1


def test_upward_imports_cycles_and_sdp_breaks_count_as_before(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    # store now leans on x, which leans back: a cycle of two, and a clear SDP break from store
    (root / "store.py").write_text("from dev_org import x\n\nclass Store:\n    pass\n")
    calm = quality.measure(root, adapter=PythonAdapter(), changes={})
    unknown = quality.measure(root, adapter=PythonAdapter())
    for doc in (calm, unknown):
        assert doc["system"]["modules_in_cycles"] == 2
        assert doc["system"]["sdp_clear"] == 1  # store (I 0.25) leans on x (I 0.5)
        assert doc["system"]["zone_of_pain"] == ["store"]
    # two in the cycle and the SDP share round(10 * 1 / 4) count either way;
    # only store's zone of pain, unchanging, drops out
    assert calm["system"]["coupling_points"] == 2 + 2
    assert unknown["system"]["coupling_points"] == 2 + 2 + 1


def test_the_quality_views_explain_that_only_painful_modules_count() -> None:
    doc: dict[str, Any] = {"system": {"zone_of_pain": ["store", "labels"]}}
    zone = dict(quality_layers.note_rows(doc))["zone of pain"]
    assert zone.startswith("2 modules")
    assert "only the painful ones, which keep changing, count in the grade" in zone
    console = Console(width=200, record=True)
    console.print(quality_rows.explain(doc))
    assert "painful modules" in console.export_text()


def test_the_painful_rule_is_the_one_the_quality_view_marks() -> None:
    assert stability.is_painful(stability.PAINFUL_CHANGES, in_pain=True)
    assert not stability.is_painful(stability.PAINFUL_CHANGES - 1, in_pain=True)
    assert not stability.is_painful(99, in_pain=False)
    doc: dict[str, Any] = {"modules": [{"module": "m", "in_pain": True, "changes": 5}], "system": {}}
    stability.mark_painful(doc)
    assert doc["system"]["painful"] == ["m"]
