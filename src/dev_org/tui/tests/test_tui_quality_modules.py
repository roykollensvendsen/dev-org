"""The Quality tab's Modules view lists every module with its measures (issue #1698)."""

from __future__ import annotations

import asyncio
import gc
import json
import time
from pathlib import Path
from typing import Any

import pytest
from textual.widgets import DataTable

from dev_org.tui import screens
from dev_org.tui.quality import modules as quality_modules
from dev_org.tui.quality.screen import QualityTab
from dev_org.tui.tests.test_top_key_speed import ROUNDS
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

#: dev-org's own kept quality document, the real data the recorded screens draw.
DOC: dict[str, Any] = json.loads(Path(screens.__file__).with_name("shots_quality.json").read_text())
#: TUI-17: switching to the view or moving a row costs at most this much of the view's own time.
LIMIT = 0.1
HEADERS = [label for label, _, _ in quality_modules.COLUMNS]


def _labels(table: DataTable[Any]) -> list[str]:
    return [column.label.plain for column in table.columns.values()]


def test_the_modules_view_lists_every_module_with_its_measures() -> None:
    async def run() -> None:
        async def reader() -> dict[str, Any]:
            return DOC

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(140, 40)) as pilot:
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            for _ in range(5):
                await pilot.press("tab")
            await pilot.pause(0.4)
            tab = view.screen.query_one(QualityTab)
            await pilot.press("right", "right")
            await pilot.pause()
            table = view.screen.query_one("#quality_t", DataTable)
            assert tab.view == "Modules"
            assert "Modules" in str(view.screen.query_one("#quality_head").render())
            # Every module, once, under the sixteen columns; opened sorted on CC>10, largest first.
            assert sorted(tab.keys) == sorted(m["module"] for m in DOC["modules"])
            assert _labels(table) == ["▼CC>10" if h == "CC>10" else h for h in HEADERS]
            over_10 = [int(table.get_row_at(i)[3].plain) for i in range(table.row_count)]
            assert over_10 == sorted(over_10, reverse=True)
            # 's' sorts on the next column and marks it; 'S' goes back.
            await pilot.press("s")
            await pilot.pause()
            assert _labels(table)[4] == "▼CC>20"
            await pilot.press("S", "S", "S", "S")
            await pilot.pause()
            assert _labels(table)[0] == "▲module"
            assert tab.keys == sorted(tab.keys, key=str.lower)
            # Left goes back past Hotspots to the Summary tree.
            await pilot.press("left", "left")
            await pilot.pause()
            assert tab.view == "Summary"
            assert tab.keys[0] == "system"

    asyncio.run(run())


def test_a_module_row_shows_each_measure_coloured() -> None:
    pain = {
        "module": "state",
        "layer": "state",
        "lines": 2500,
        "over_10": 2,
        "over_20": 1,
        "cc_max": 24,
        "fan_in": 9,
        "fan_out": 1,
        "instability": 0.1,
        "abstractness": 0.0,
        "distance": 0.9,
        "in_pain": True,
        "sdp_breaks": 1,
        "upward_imports": 3,
        "in_cycle": True,
        "coverage": 64.2,
        "noqa": 2,
    }
    cells = quality_modules.cells(pain)
    assert [c.plain for c in cells] == [
        "state", "state", "2,500", "2", "1", "24", "9", "1", "0.10", "0.00", "0.90", "1", "3", "●", "64", "2",
    ]  # fmt: skip
    assert str(cells[10].style) == "red"  # D, in the zone of pain
    assert str(cells[12].style) == "red"  # imports up the layers
    assert str(cells[14].style) == "red"  # coverage under 70
    calm = quality_modules.cells({**pain, "in_pain": False, "coverage": None, "in_cycle": False})
    assert str(calm[10].style) == "dim"
    assert calm[13].plain == calm[14].plain == quality_modules.NONE
    # Unmeasured coverage sorts last, whichever way the column runs.
    doc = {"modules": [{**pain, "module": "a", "coverage": None}, {**pain, "module": "b"}]}
    assert [key for key, _ in quality_modules.rows(doc, 14)] == ["b", "a"]


@pytest.mark.speed
def test_switching_to_the_modules_view_and_moving_its_rows_stays_inside_a_tenth_of_a_second() -> None:
    keys = ["right", "right", "down", "down", "end", "home", "s", "S", "down", "left", "right"]

    async def run() -> list[float]:
        took: list[float] = []

        async def reader() -> dict[str, Any]:
            return DOC

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(140, 40)) as pilot:
            view.speed = 0
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            for _ in range(5):
                await pilot.press("tab")
            await pilot.pause(0.4)
            for key in keys:
                cpu = time.process_time()
                await pilot.press(key)
                await pilot.pause()
                took.append(time.process_time() - cpu)
            assert view.screen.query_one(QualityTab).view == "Modules"
        return took

    best: list[float] = []
    for _ in range(ROUNDS * 2):
        gc.collect()
        gc.disable()
        try:
            took = asyncio.run(run())
        finally:
            gc.enable()
        best = [min(a, b) for a, b in zip(best, took, strict=True)] if best else took
        if all(t < LIMIT for t in best):
            break
    slow = {f"{i}:{keys[i]}": round(t, 3) for i, t in enumerate(best) if t >= LIMIT}
    assert not slow, f"keys over {LIMIT} s: {slow}"
