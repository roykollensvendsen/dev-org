"""The project's Quality tab: grades per system, layer and module (issue #1668)."""

from __future__ import annotations

import asyncio
import json
import operator
import os
import time
from pathlib import Path
from typing import Any

import pytest
from textual.widgets import DataTable, TabbedContent

from dev_org.agents.quality_python import PythonAdapter
from dev_org.core import quality as core_quality
from dev_org.tui import quality as quality_tab
from dev_org.tui import quality_rows, screens
from dev_org.tui.quality import Explain, QualityTab
from dev_org.tui.tests.test_top_key_speed import LIMIT, ROUNDS
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

PACKAGE = Path(__file__).resolve().parents[2]


def _doc() -> dict[str, Any]:
    """The same measure ``dev-org quality --json`` runs, on a few real modules."""
    return core_quality.measure(PACKAGE / "tui", adapter=PythonAdapter())


def _names(table: DataTable[Any]) -> list[str]:
    return [str(table.get_row_at(i)[0]) for i in range(table.row_count)]


def _every_module_has_its_row(tab: QualityTab, table: DataTable[Any], doc: dict[str, Any]) -> None:
    assert len(_names(table)) == 1 + len(doc["layers"]) + len(doc["modules"])
    for mod in doc["modules"]:
        assert f"{mod['layer']}/{mod['module']}" in tab.keys
    first = doc["modules"][0]
    cells = [str(c) for c in table.get_row_at(tab.keys.index(f"{first['layer']}/{first['module']}"))]
    assert first["module"] in cells[0]
    assert f"{first['over_10']} CC>10, max {first['cc_max']}" in cells[2]
    assert f"{first['upward_imports']} up" in cells[3]
    assert "lines" in cells[5]


def test_the_quality_tab_lists_system_layers_and_modules_with_grades() -> None:
    doc = _doc()
    asked: list[int] = []

    async def reader() -> dict[str, Any]:
        asked.append(1)
        return doc

    async def press(pilot: Any, key: str) -> None:
        await pilot.press(key)

    async def go() -> None:
        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(140, 40)) as pilot:
            view.speed = 0
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            tabs = view.screen.query_one("#tabs", TabbedContent)
            for _ in range(5):
                await press(pilot, "tab")
            assert tabs.active == "quality"
            await pilot.pause(quality_tab.READ_AFTER_S + 0.2)
            tab = view.screen.query_one(QualityTab)
            table = tab.query_one("#quality_t", DataTable)
            assert view.focused is table
            names = _names(table)
            # The whole system first, then one row per layer, worst first.
            assert names[0] == "● whole system"
            assert len(names) == 1 + len(doc["layers"])
            layers = [row["layer"] for row in quality_rows.worst_first(doc)]
            # A layer's name may hold a space ("level 0"), so match the row's end.
            assert all(n.endswith(f" {layer}") for n, layer in zip(names[1:], layers, strict=True))
            grades = {str(table.get_row_at(i)[1]).strip() for i in range(table.row_count)}
            assert grades <= set("ABCDE")
            # Enter folds each layer's modules out, so every module has its row.
            for layer in layers:
                table.move_cursor(row=tab.keys.index(layer))
                await press(pilot, "enter")
                assert tab.keys[table.cursor_row] == layer
            _every_module_has_its_row(tab, table, doc)
            why = str(tab.query_one("#quality_why").render())
            assert f"System {doc['system']['grade']}" in why
            assert "bottleneck" in why
            for _ in range(3):
                await press(pilot, "down")
            await press(pilot, "question_mark")
            assert isinstance(view.screen, Explain)
            await press(pilot, "escape")
            await press(pilot, "shift+tab")
            await press(pilot, "tab")
            assert tabs.active == "quality"
            await pilot.pause(quality_tab.READ_AFTER_S + 0.2)
            assert asked == [1]  # measured once, not on every key or visit

    asyncio.run(go())


def test_switching_to_the_quality_tab_and_moving_its_rows_stays_inside_a_fifth_of_a_second() -> None:
    # A larger real document: the commands, some 70 modules, every layer folded out.
    doc = core_quality.measure(PACKAGE / "commands", adapter=PythonAdapter())
    # From the last layer up, Enter folds each layer out and Up reaches the one above it.
    keys = (
        ["tab"] * 5
        + ["end"]
        + ["enter", "up"] * len(doc["layers"])
        + ["down"] * 20
        + ["pagedown", "end", "home"]
    )
    keys += ["question_mark", "escape", "shift+tab", "tab"]

    async def reader() -> dict[str, Any]:
        return doc

    async def run() -> list[float]:
        took: list[float] = []
        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(140, 40)) as pilot:
            view.speed = 0
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            for i, key in enumerate(keys):
                cpu = time.process_time()
                await pilot.press(key)
                await pilot.pause()
                took.append(time.process_time() - cpu)
                if i == 4:  # the tab is shown: let its document arrive before the row keys
                    await pilot.pause(quality_tab.READ_AFTER_S + 0.2)
            assert len(view.screen.query_one(QualityTab).keys) == 1 + len(doc["layers"]) + len(doc["modules"])
        return took

    # Processor time, best of five rounds per key, as test_top_key_speed measures (issue #1624).
    best: list[float] = []
    for _ in range(ROUNDS):
        took = asyncio.run(run())
        best = [min(a, b) for a, b in zip(best, took, strict=True)] if best else took
        if max(best) < LIMIT:
            break
    slow = {f"{i}:{keys[i]}": round(t, 3) for i, t in enumerate(best) if t >= LIMIT}
    assert not slow, f"keys over {LIMIT} s: {slow}"


SNAPSHOTS = Path(__file__).parent / "snapshots" / "top"


def _quality_screen(width: int, height: int) -> str:
    """The Quality tab drawn on a frozen real document, its worst layer folded out."""
    doc: dict[str, Any] = json.loads((SNAPSHOTS / "quality-measured.json").read_text(encoding="utf-8"))

    async def reader() -> dict[str, Any]:
        return doc

    async def go() -> str:
        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(width, height)) as pilot:
            view.speed = 0
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            for _ in range(5):
                await pilot.press("tab")
            await pilot.pause(quality_tab.READ_AFTER_S + 0.2)
            tab = view.screen.query_one(QualityTab)
            table = tab.query_one("#quality_t", DataTable)
            table.move_cursor(row=1)  # the worst layer comes first under the system
            await pilot.press("enter")
            await pilot.pause()
            compositor = operator.attrgetter("_compositor")(view.screen)
            lines = ["".join(seg.text for seg in strip).rstrip() for strip in compositor.render_strips()]
        return "\n".join(lines) + "\n"

    return asyncio.run(go())


@pytest.mark.parametrize(("width", "height"), [(80, 24), (120, 32)])
def test_the_quality_tab_matches_its_snapshot_on_real_data(width: int, height: int) -> None:
    drawn = _quality_screen(width, height)
    path = SNAPSHOTS / f"quality-{width}.txt"
    if os.environ.get("UPDATE_SNAPSHOTS"):
        path.write_text(drawn, encoding="utf-8")
    assert drawn == path.read_text(encoding="utf-8")
    assert "Quality" in drawn
    assert "● whole system" in drawn
    assert "bottleneck" in drawn


def test_the_tree_draws_the_system_layers_and_open_modules() -> None:
    doc = _doc()
    rows = quality_rows.tree(doc)
    assert next(key for key, _ in rows) == "system"
    assert len(rows) == 1 + len(doc["layers"])
    assert all(len(cells) == len(quality_rows.COLUMNS) for _, cells in rows)
    layer = doc["layers"][0]["layer"]
    opened = quality_rows.tree(doc, frozenset({layer}))
    inside = [m for m in doc["modules"] if m["layer"] == layer]
    assert len(opened) == len(rows) + len(inside)
    assert quality_rows.tree({}) == []


def test_the_bottleneck_names_the_worst_dimension() -> None:
    doc = {
        "system": {
            "grade": "C",
            "grades": {"complexity": "B", "coupling": "E", "coverage": None, "size": "E"},
            "upward_imports": 7,
            "files_over_800": 3,
        }
    }
    line = quality_rows.bottleneck(doc)
    assert "System C" in line
    assert "coupling E" in line  # coupling wins the tie with size
    assert "7 imports point up the layers" in line
    assert quality_rows.bottleneck({}) == ""


def test_the_document_is_measured_once_per_commit(tmp_path: Path, monkeypatch: Any) -> None:
    runs: list[Path] = []

    async def measure(root: Path) -> bytes:
        runs.append(root)
        return json.dumps({"system": {"grade": "B"}}).encode()

    monkeypatch.setattr(quality_tab, "_measure", measure)
    monkeypatch.setattr(quality_tab, "_cache_file", lambda c: tmp_path / f"{c}.json")
    monkeypatch.setattr(quality_tab, "checkout", lambda: tmp_path)
    monkeypatch.setattr(quality_tab, "commit_of", lambda _root: "abc123")
    monkeypatch.setattr(quality_tab, "_BY_COMMIT", {})
    first = asyncio.run(quality_tab.read_quality())
    second = asyncio.run(quality_tab.read_quality())
    assert first == second == {"system": {"grade": "B"}}
    assert len(runs) == 1
    # A new view on the same commit reads the kept document, not a new measurement.
    monkeypatch.setattr(quality_tab, "_BY_COMMIT", {})
    assert asyncio.run(quality_tab.read_quality()) == first
    assert len(runs) == 1
    assert (tmp_path / "abc123.json").is_file()
