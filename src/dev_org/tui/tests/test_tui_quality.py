"""The project's Quality tab: grades per system, layer and module (issue #1668)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from textual.widgets import DataTable, TabbedContent

from dev_org.core import quality as core_quality
from dev_org.tui import quality as quality_tab
from dev_org.tui import screens
from dev_org.tui.quality import QualityTab
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

ROOT = Path(__file__).resolve().parents[2]


def _doc() -> dict[str, Any]:
    return core_quality.measure(ROOT / "tui")


def test_the_quality_tab_lists_system_layers_and_modules_with_grades() -> None:
    doc = _doc()
    asked: list[int] = []

    async def reader() -> dict[str, Any]:
        asked.append(1)
        return doc

    async def go() -> None:
        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(120, 38)) as pilot:
            view.speed = 0
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            tabs = view.screen.query_one("#tabs", TabbedContent)
            for _ in range(5):
                await pilot.press("tab")
            spent = []
            await pilot.pause()
            assert tabs.active == "quality"
            tab = view.screen.query_one(QualityTab)
            table = tab.query_one("#quality_t", DataTable)
            assert view.focused is table
            names = [str(table.get_row_at(i)[0]) for i in range(table.row_count)]
            grades = [str(table.get_row_at(i)[1]) for i in range(table.row_count)]
            assert names[0] == "system"
            layers = [n for n in names if n.startswith("layer ")]
            assert len(layers) == len(doc["layers"])
            assert names[1 : 1 + len(layers)] == layers
            assert len(names) == 1 + len(layers) + len(doc["modules"])
            assert set(grades) <= set("ABCDE")
            for _ in range(3):
                start = time.perf_counter()
                await pilot.press("down")
                spent.append(time.perf_counter() - start)
            assert table.cursor_row == 3
            await pilot.press("shift+tab", "tab")
            assert tabs.active == "quality"
            assert asked == [1]  # measured once, not on every key or visit
            assert max(spent) < 0.2

    asyncio.run(go())


def test_rows_keep_the_order_and_columns_of_the_document() -> None:
    rows = quality_tab.rows(_doc())
    assert rows[0][0] == "system"
    assert all(len(r) == len(quality_tab.COLUMNS) for r in rows)
    assert quality_tab.rows({}) == []


def test_the_document_is_read_once_per_commit(tmp_path: Path, monkeypatch: Any) -> None:
    calls: list[list[str]] = []

    async def run(argv: list[str], _cwd: Path) -> bytes:
        calls.append(argv)
        return b"abc123\n" if argv[0] == "git" else b'{"system": {"grade": "B"}}'

    monkeypatch.setattr(quality_tab, "_run", run)
    monkeypatch.setattr(quality_tab, "_cache_file", lambda c: tmp_path / f"{c}.json")
    monkeypatch.setattr(quality_tab, "checkout", lambda: tmp_path)
    monkeypatch.setattr(quality_tab, "_BY_COMMIT", {})
    first = asyncio.run(quality_tab.read_quality())
    second = asyncio.run(quality_tab.read_quality())
    assert first == second == {"system": {"grade": "B"}}
    assert sum(1 for a in calls if a[0] != "git") == 1
    assert (tmp_path / "abc123.json").is_file()
