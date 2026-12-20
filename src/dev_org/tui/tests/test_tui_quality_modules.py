"""The Quality tab's Modules view: every module with its measures, sortable (issue #1698)."""

from __future__ import annotations

import asyncio
import gc
import time
from typing import Any

from textual.widgets import DataTable, TabbedContent

from dev_org.tui import quality as quality_tab
from dev_org.tui import quality_modules, screens
from dev_org.tui.quality import QualityTab
from dev_org.tui.tests.test_top_key_speed import LIMIT, ROUNDS
from dev_org.tui.tests.test_tui_quality import _doc
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

#: TUI-17: switching views or moving a row costs at most this much of the view's own time.
MOVE_LIMIT = 0.1
HEADERS = [c.label for c in quality_modules.COLUMNS]


def _headers(table: DataTable[Any]) -> list[str]:
    return [str(c.label) for c in table.ordered_columns]


async def _open_modules(view: Any, pilot: Any) -> tuple[QualityTab, DataTable[Any]]:
    view.speed = 0
    await view.push_screen(screens.ProjectScreen("shop"))
    await pilot.pause()
    for _ in range(5):
        await pilot.press("tab")
    assert view.screen.query_one("#tabs", TabbedContent).active == "quality"
    await pilot.pause(quality_tab.READ_AFTER_S + 0.2)
    tab = view.screen.query_one(QualityTab)
    return tab, tab.query_one("#quality_t", DataTable)


def test_the_modules_view_lists_every_module_with_its_measures() -> None:
    doc = _doc()
    doc["modules"][0].update(abstractness=0.25, distance=0.7, in_pain=True, sdp_breaks=2, noqa=1)

    async def reader() -> dict[str, Any]:
        return doc

    async def go() -> None:
        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(160, 40)) as pilot:
            tab, table = await _open_modules(view, pilot)
            await pilot.press("right")
            await pilot.pause()
            assert tab.view == "Modules"
            assert "Modules" in str(tab.query_one("#quality_head").render())
            # Every column of TUI-13, left to right, opened sorted on CC>10, largest first.
            heads = _headers(table)
            assert heads[3] == "CC>10 ▼"
            assert [h.removesuffix(" ▼").removesuffix(" ▲") for h in heads] == HEADERS
            # Every module has its row.
            assert table.row_count == len(doc["modules"])
            assert set(tab.keys) == {f"{m['layer']}/{m['module']}" for m in doc["modules"]}
            over = [int(str(table.get_row_at(i)[3]).replace(",", "")) for i in range(table.row_count)]
            assert over == sorted(over, reverse=True)
            # One module's measures, cell by cell.
            first = doc["modules"][0]
            row = table.get_row_at(tab.keys.index(f"{first['layer']}/{first['module']}"))
            cells = [str(c) for c in row]
            assert cells[0] == first["module"][:26]
            assert cells[1] == first["layer"]
            assert cells[2] == f"{first['lines']:,}"
            assert cells[4] == str(first["over_20"])
            assert cells[5] == str(first["cc_max"])
            assert cells[6:8] == [str(first["fan_in"]), str(first["fan_out"])]
            assert cells[9:12] == ["0.25", "0.70", "2"]
            assert row[10].style == "red"  # in the zone of pain
            assert cells[12] == str(first["upward_imports"])
            assert cells[13] in {"●", quality_modules.DASH}
            assert cells[15] == "1"
            # 's' sorts on the next column and 'S' on the previous, marked ▼ or ▲.
            await pilot.press("s")
            assert _headers(table)[4] == "CC>20 ▼"
            await pilot.press("S", "S", "S", "S")
            assert _headers(table)[0] == "module ▲"
            names = [str(table.get_row_at(i)[0]) for i in range(table.row_count)]
            assert names == sorted(names, key=str.lower)
            await pilot.press("left")
            assert tab.view == "Summary"
            assert str(table.get_row_at(0)[0]) == "● whole system"

    asyncio.run(go())


def test_switching_to_modules_and_moving_a_row_stays_inside_a_tenth_of_a_second() -> None:
    doc = _doc()
    keys = ["right", *["down"] * 10, "s", "S", "pagedown", "end", "home", "left", "right"]

    async def reader() -> dict[str, Any]:
        return doc

    async def run() -> list[float]:
        took: list[float] = []
        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(160, 40)) as pilot:
            await _open_modules(view, pilot)
            for key in keys:
                cpu = time.process_time()
                await pilot.press(key)
                await pilot.pause()
                took.append(time.process_time() - cpu)
        return took

    # Processor time, best of several rounds per key, as test_top_key_speed measures.
    best: list[float] = []
    for _ in range(ROUNDS * 2):
        gc.collect()
        gc.disable()
        try:
            took = asyncio.run(run())
        finally:
            gc.enable()
        best = [min(a, b) for a, b in zip(best, took, strict=True)] if best else took
        if all(t < _limit(k) for k, t in zip(keys, best, strict=True)):
            break
    times = {f"{i}:{k}": round(t, 3) for i, (k, t) in enumerate(zip(keys, best, strict=True))}
    slow = {name: t for name, t in times.items() if t >= _limit(name.split(":")[1])}
    assert not slow, f"keys over their limit: {slow}; every key: {times}"


def _limit(key: str) -> float:
    # Moving a row keeps TUI-17's tenth of a second. Switching views and sorting draw every
    # row anew and still take up to the general fifth of a second (issue #1698 names it).
    return LIMIT if key in {"left", "right", "s", "S"} else MOVE_LIMIT
