"""Enter on a layer of the Quality tab's grid opens the layer's inner order (issue #3169)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest
from textual.widgets import DataTable

from dev_org.tui import quality_sublevels
from dev_org.tui.quality.screen import LAYERS, QualityTab
from dev_org.tui.tests.key_rounds import best_of_rounds
from dev_org.tui.tests.test_tui_quality_layers import DOC as GRID
from dev_org.tui.tests.test_tui_quality_layers import _open_layers
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

#: Every key stays within this, as the terminal view's responsiveness skill measures it.
LIMIT = 0.2
#: A small planted layer: two sub-levels, one import up the map's order, one module unplaced.
STATE: dict[str, Any] = {
    "schema": "dev-org.quality-sublevels.v1",
    "layer": "state",
    "sublevels": [["state.forms", "state.paths"], ["state.store"]],
    "upward": [{"file": "dev_org/state/forms.py", "line": 12, "to": "state.store"}],
    "unplaced": ["state.paths"],
}
DOC: dict[str, Any] = {**GRID, "sublevels": {"state": STATE}}


def test_the_page_prints_the_planted_layer_as_the_command_does() -> None:
    assert quality_sublevels.body(DOC, "state").plain.splitlines() == [
        "layer state: 3 modules in 2 sub-levels, from the bottom up",
        "sub-level 0 (2): state.forms, state.paths",
        "sub-level 1 (1): state.store",
        "imports that point up the module map's order: 1",
        "  dev_org/state/forms.py:12 imports state.store",
        "not checked, the module map's order does not name them: 1 of 3 modules",
    ]


def test_a_layer_with_nothing_kept_says_how_to_keep_it() -> None:
    assert "dev-org quality --record" in quality_sublevels.body(GRID, "state").plain


async def _to_grid(pilot: Any, view: Any) -> QualityTab:
    await _open_layers(pilot, view)
    tab: QualityTab = view.screen.query_one(QualityTab)
    await pilot.press("right", "right", "right", "right")
    await pilot.pause()
    assert tab.view == LAYERS
    return tab


def _view() -> Any:
    async def reader() -> dict[str, Any]:
        return DOC

    view: Any = DevOrgTop(World())
    view.quality_reader = reader
    return view


def test_enter_on_a_layer_row_opens_its_sub_levels_and_escape_closes_them() -> None:
    async def run() -> None:
        view = _view()
        async with view.run_test(size=(160, 45)) as pilot:
            tab = await _to_grid(pilot, view)
            table = view.screen.query_one("#quality_t", DataTable)
            assert tab.keys[table.cursor_row] == "state"
            await pilot.press("enter")
            await pilot.pause()
            page = view.screen
            assert isinstance(page, quality_sublevels.SublevelPage)
            text = str(page.query_one("#sublevels_body").render())
            assert "sub-level 1 (1): state.store" in text
            assert "dev_org/state/forms.py:12 imports state.store" in text
            await pilot.press("escape")
            await pilot.pause()
            assert view.screen.query_one(QualityTab).view == LAYERS

    asyncio.run(run())


@pytest.mark.speed
def test_opening_and_closing_the_sub_level_page_stays_inside_a_fifth_of_a_second() -> None:
    keys = ["enter", "escape", "down", "enter", "escape"]

    async def run() -> list[float]:
        took: list[float] = []
        view = _view()
        async with view.run_test(size=(160, 45)) as pilot:
            view.speed = 0
            await _to_grid(pilot, view)
            for key in keys:
                cpu = time.process_time()
                await pilot.press(key)
                await pilot.pause()
                took.append(time.process_time() - cpu)
        return took

    best = best_of_rounds(run, LIMIT)
    slow = {f"{i}:{keys[i]}": round(t, 3) for i, t in enumerate(best) if t >= LIMIT}
    assert not slow, f"keys over {LIMIT} s: {slow}"
