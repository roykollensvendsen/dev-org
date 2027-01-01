"""Each module row of ``dev-org quality`` carries abstractness, distance, SDP and noqa (issue #2085)."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from textual.widgets import DataTable

from dev_org.adapters.agents import quality_python
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.entries.tui import screens
from dev_org.entries.tui.quality import modules as quality_modules
from dev_org.entries.tui.quality import rows as table_rows
from dev_org.entries.tui.quality.screen import QualityTab
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import World

if TYPE_CHECKING:
    from pathlib import Path

#: Built in two parts so this file carries no switched-off rule of its own.
OFF = "# " + "noqa"
#: base is abstract and stable; leaf imports nothing; mid leans on base and on hub;
#: hub is imported by three and imports leaf. the noqa in a.py switches one limit off.
FILES = {
    "base.py": "from typing import Protocol\n\nclass Port(Protocol):\n    pass\n\nclass Thing:\n    pass\n",
    "leaf.py": "class Leaf:\n    pass\n",
    "hub.py": "from dev_org import leaf\n",
    "mid.py": "from dev_org import base, hub\n",
    "a.py": f"from dev_org import hub, mid\nx = 1  {OFF}: C901, E501\n",
    "b.py": "from dev_org import hub, mid, leaf\n",
}


def _measure(tmp_path: Path) -> dict[str, object]:
    root = tmp_path / "dev_org"
    root.mkdir()
    for name, text in FILES.items():
        (root / name).write_text(text)
    return quality.measure(root, adapter=PythonAdapter())


def _rows(doc: dict[str, object]) -> dict[str, dict[str, object]]:
    return {str(m["module"]): m for m in doc["modules"]}  # type: ignore[attr-defined]


def test_each_module_row_carries_abstractness_distance_sdp_and_noqa(tmp_path: Path) -> None:
    rows = _rows(_measure(tmp_path))
    base, hub, mid = rows["base"], rows["hub"], rows["mid"]
    assert base["abstractness"] == 0.5  # one Protocol of two classes
    assert base["instability"] == 0.0
    assert base["distance"] == 0.5  # |0.5 + 0 - 1|
    assert rows["leaf"]["abstractness"] == 0.0
    assert hub["instability"] == 0.25  # one out, three in
    assert mid["instability"] == round(2 / 4, 2)
    # mid (I 0.5) leans on base (I 0) and hub (I 0.25): both more stable, so no break
    assert mid["sdp_violations"] == 0
    # leaf has I 0, a module of I 0 leaning on nothing breaks nothing
    assert rows["a"]["noqa"] == 1
    assert rows["b"]["noqa"] == 0
    for row in rows.values():
        assert {"abstractness", "distance", "sdp_violations", "noqa"} <= set(row)


def test_an_import_of_a_less_stable_module_is_an_sdp_violation(tmp_path: Path) -> None:
    doc = _measure(tmp_path)
    rows = _rows(doc)
    # hub (I 0.25) imports leaf (I 0.0): fine; base imports nothing.
    # mid (I 0.5) is imported by a and b (I 1.0); a and b lean on mid and hub: no break either way.
    assert all(r["sdp_violations"] == 0 for r in rows.values())
    (tmp_path / "dev_org" / "leaf.py").write_text("from dev_org import a\n")
    rows = _rows(quality.measure(tmp_path / "dev_org", adapter=PythonAdapter()))
    # now leaf leans on a (I 1.0) while leaf itself is more stable
    assert rows["leaf"]["sdp_violations"] == 1
    assert rows["leaf"]["sdp_clear"] == 1


def test_the_coupling_grade_counts_the_zone_of_pain_and_clear_sdp_breaks(tmp_path: Path) -> None:
    root = tmp_path / "dev_org"
    root.mkdir()
    # store is concrete, imported by three and imports nothing: the zone of pain
    (root / "store.py").write_text("class Store:\n    pass\n")
    for name in ("x", "y", "z"):
        (root / f"{name}.py").write_text("from dev_org import store\n")
    doc = quality.measure(root, adapter=PythonAdapter())
    rows = _rows(doc)
    assert rows["store"]["in_pain"] is True
    assert rows["store"]["distance"] == 1.0
    assert rows["store"]["grades"]["coupling"] == "B"  # type: ignore[index]
    system = doc["system"]
    assert system["zone_of_pain"] == ["store"]
    assert system["sdp_clear"] == 0
    # the old score is kept beside the grade; the grade comes from propagation cost (issue #4150)
    assert system["coupling_points"] == 1
    assert system["propagation_cost"] == 43.75  # (1 + 2 + 2 + 2) / 16
    assert system["grades"]["coupling"] == "E"
    layer_pain = sum(int(layer["in_pain"]) for layer in doc["layers"])
    assert layer_pain == 1


def test_noqa_counts_only_switched_off_complexity_limits() -> None:
    text = f"a = 1  {OFF}: PLR0913\nb = 2  {OFF}: E501\nc = 3  {OFF}: C901, PLR0912 - reason\n"
    assert quality_python.noqa_count(text) == 3


def test_a_module_row_carries_sdp_breaks_under_the_demos_name_too(tmp_path: Path) -> None:
    for row in _rows(_measure(tmp_path)).values():
        assert row["sdp_breaks"] == row["sdp_violations"]


def test_the_bottleneck_line_names_the_zone_of_pain_and_sdp_like_the_demo(tmp_path: Path) -> None:
    root = tmp_path / "dev_org"
    root.mkdir()
    (root / "store.py").write_text("class Store:\n    pass\n")
    for name in ("x", "y", "z"):
        (root / f"{name}.py").write_text("from dev_org import store\n")
    doc: dict[str, Any] = quality.measure(root, adapter=PythonAdapter())
    words = table_rows.coupling_words(doc["system"])
    assert words == (
        "0 imports up the layers, 0 modules in cycles, "
        "1 in the zone of pain, 0 leaning on a less stable module"
    )
    doc["system"]["grades"] = {"coupling": "C", "complexity": "A"}
    assert "1 in the zone of pain" in table_rows.bottleneck(doc)


def test_the_modules_table_shows_the_new_measures(tmp_path: Path) -> None:
    doc = _measure(tmp_path)
    labels = [label for label, _, _ in quality_modules.COLUMNS]
    cells = dict(quality_modules.rows(doc))
    base = dict(zip(labels, cells["base"], strict=True))
    assert base["A"].plain == "0.50"
    assert base["D"].plain == "0.50"
    assert base["SDP"].plain == "0"
    assert base["noqa"].plain == "0"


def test_a_module_row_without_sdp_or_noqa_shows_a_dash_not_zero() -> None:
    labels = [label for label, _, _ in quality_modules.COLUMNS]
    row = dict(zip(labels, quality_modules.cells({"module": "bare", "layer": "core"}), strict=True))
    assert row["SDP"].plain == quality_modules.NONE
    assert row["noqa"].plain == quality_modules.NONE


#: The terminal width the demo's Modules picture is drawn at.
SCREEN_WIDTH = 150


def _header_line(doc: dict[str, Any], *keys: str) -> str:
    """The header line of the real Quality tab's Modules table, drawn at 150 columns."""

    async def run() -> str:
        async def reader() -> dict[str, Any]:
            return doc

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(SCREEN_WIDTH, 40)) as pilot:
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            for _ in range(5):
                await pilot.press("tab")
            await pilot.pause(0.4)
            await pilot.press("right", "right", "right", *keys)
            await pilot.pause()
            assert view.screen.query_one(QualityTab).view == "Modules"
            table = view.screen.query_one("#quality_t", DataTable)
            assert table.region.right <= SCREEN_WIDTH
            return "".join(segment.text for segment in table.render_line(0))

    return asyncio.run(run())


def test_the_modules_table_header_reads_noqa_in_full_at_150_columns(tmp_path: Path) -> None:
    doc = _measure(tmp_path)
    # Opened sorted on CC>10, and sorted on noqa itself, where the header carries its mark.
    for keys in ((), ("S",)):
        head = _header_line(doc, *keys)
        assert "CC max" in head
        assert head.split()[-1].lstrip("▼▲") == "noqa"
