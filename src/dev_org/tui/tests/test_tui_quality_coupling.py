"""The Quality tab's Coupling hotspots view, reached by keys as a person reaches it (issue #3094)."""

from __future__ import annotations

import asyncio
from typing import Any

from textual.widgets import DataTable

from dev_org.tui.quality import coupling
from dev_org.tui.quality.screen import Explain, QualityTab
from dev_org.tui.tests.test_tui_quality_jobs import _open
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

DOC: dict[str, Any] = {
    "modules": [
        {"module": "calm", "layer": "core", "fan_in": 40, "changes": 0, "lines": 10},
        {"module": "tui", "layer": "tui", "fan_in": 3, "fan_out": 9, "changes": 9, "lines": 1200},
        {"module": "state", "layer": "state", "fan_in": 30, "fan_out": 0, "changes": 5, "lines": 2500,
         "instability": 0.0, "distance": 0.9, "in_pain": True},
    ],
}  # fmt: skip


def test_right_twice_opens_the_coupling_hotspots_highest_score_first() -> None:
    async def run() -> None:
        async def reader() -> dict[str, Any]:
            return DOC

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(120, 40)) as pilot:
            await _open(view, pilot)
            await pilot.press("right", "right")
            await pilot.pause()
            tab = view.screen.query_one(QualityTab)
            table = view.screen.query_one("#quality_t", DataTable)
            assert tab.view == coupling.VIEW
            assert tab.keys == ["state", "tui"]  # calm never changed, so it is not a hotspot
            assert [cell.plain for cell in table.get_row_at(0)] == [
                "1", "state", "state", "30", "0", "0.00", "0.90", "5", "●", "0", "150", "2,500",
            ]  # fmt: skip
            assert table.virtual_size.width <= table.size.width  # every column fits 120 columns
            await pilot.press("question_mark")
            await pilot.pause()
            assert isinstance(view.screen, Explain)
            assert view.screen.view == coupling.VIEW

    asyncio.run(run())


def test_an_empty_ranking_says_why() -> None:
    doc = {"modules": [{"module": "calm", "fan_in": 40, "changes": 0}]}
    assert coupling.title(doc) == coupling.note(doc).plain == coupling.EMPTY
    assert coupling.title(DOC) == coupling.TITLE
    assert coupling.note(DOC).plain == ("Top: state, 30 modules use it and it changed 5 times in 30 days.")
