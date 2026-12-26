"""The Quality tab's Coupling hotspots view, reached by keys as a person reaches it (issue #3094)."""

from __future__ import annotations

import asyncio
from typing import Any

from rich.console import Console
from textual.widgets import DataTable

from dev_org.tui.quality import coupling, coupling_trend, coverage, hotspots, jobs
from dev_org.tui.quality.screen import LAYERS, Explain, QualityTab
from dev_org.tui.tests import number_columns
from dev_org.tui.tests.test_top_matches_demo import _text
from dev_org.tui.tests.test_tui_quality_jobs import _open, to_view
from dev_org.tui.tests.test_tui_quality_modules import DOC as REAL_DOC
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


#: Users holds coloured and plain numbers; score and lines hold thousands and less.
MIXED: dict[str, Any] = {
    "modules": [
        {"module": "state", "layer": "state", "fan_in": 65, "fan_out": 0, "changes": 24, "lines": 3873,
         "instability": 0.0, "distance": 0.71, "in_pain": True, "sdp_clear": 6},
        {"module": "agents", "layer": "agents", "fan_in": 21, "fan_out": 8, "changes": 28, "lines": 8331,
         "instability": 0.28, "distance": 0.5, "sdp_clear": 1},
        {"module": "providers", "layer": "machines", "fan_in": 6, "fan_out": 1, "changes": 8, "lines": 722,
         "instability": 0.1, "distance": 1},
    ],
}  # fmt: skip


def _drawn(doc: dict[str, Any], views: tuple[str, ...]) -> dict[str, tuple[list[str], list[int]]]:
    """For each view: its misplaced numbers, and its columns with a coloured and a plain value."""
    found: dict[str, tuple[list[str], list[int]]] = {}

    async def run() -> None:
        async def reader() -> dict[str, Any]:
            return doc

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(160, 44)) as pilot:
            view.speed = 0
            await _open(view, pilot)
            tab = view.screen.query_one(QualityTab)
            table = view.screen.query_one("#quality_t", DataTable)
            for _ in tab.BUILT:
                await pilot.press("right")
                await pilot.pause()
                if tab.view in views:
                    assert table.row_count
                    assert number_columns.number_columns(table)
                    svg = view.export_screenshot()
                    found[tab.view] = (
                        number_columns.misplaced(svg, table),
                        number_columns.mixed_columns(table),
                    )

    asyncio.run(run())
    return found


def test_coloured_and_plain_numbers_line_up_under_their_header() -> None:
    wrong, mixed = _drawn(MIXED, (coupling.VIEW,))[coupling.VIEW]
    assert wrong == []
    assert [coupling.COLUMNS[index][0] for index in mixed] == ["users"]
    drawn = [cells for _, cells in coupling.rows(MIXED)]
    assert [row[5].plain for row in drawn] == ["0.00", "0.28", "0.10"]  # two digits after every point
    assert [row[6].plain for row in drawn] == ["0.71", "0.50", "1.00"]
    assert [row[10].plain for row in drawn] == ["1,560", "588", "48"]
    assert [row[11].plain for row in drawn] == ["3,873", "8,331", "722"]


def _cost_day(day: str, cost: float) -> dict[str, Any]:
    """One kept record of a day's coupling, with the propagation cost the grade rests on."""
    return {
        "measured_at": f"{day}T12:00:00+00:00",
        "commit": day,
        "system": {
            coupling_trend.COST: cost,
            "whole_store": [],
            "sdp_clear": 5,
            "zone_of_pain": [],
            "upward_imports": 0,
            "modules_in_cycles": 0,
            "modules": 200,
        },
    }


def test_the_coupling_trend_shows_the_propagation_cost_and_its_grade() -> None:
    history = [_cost_day("2026-12-01", 9.8), _cost_day("2026-12-02", 9.2), _cost_day("2026-12-03", 8.8)]
    points = coupling_trend.days(history)
    assert [p[coupling_trend.COST] for p in points] == [9.8, 9.2, 8.8]
    assert coupling_trend.grade_line(points).plain == "8.8 %, grade D, 0.8 to C"
    assert coupling_trend.next_limit(points) == 8.0
    console = Console(width=150, record=True, color_system="truecolor")
    console.print(coupling_trend.table(points))
    drawn = console.export_text()
    row = next(line for line in drawn.splitlines() if "propagation cost %" in line)
    assert row.split()[-3:] == ["8.8", "↓", "9.8"]

    async def run() -> None:
        async def reader() -> dict[str, Any]:
            return {"history": history}

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(140, 44)) as pilot:
            await _open(view, pilot)
            await pilot.press(*to_view(coupling_trend.VIEW))
            await pilot.pause()
            tab = view.screen.query_one(QualityTab)
            assert tab.view == coupling_trend.VIEW
            shown = _text(view.export_screenshot())
            assert "propagation cost" in shown
            assert "8.8 %, grade D, 0.8 to C" in shown

    asyncio.run(run())


def test_numbers_line_up_in_the_other_quality_views() -> None:
    views = (hotspots.VIEW, "Modules", LAYERS, jobs.VIEW, coverage.VIEW)
    found = _drawn(REAL_DOC, views)
    assert {view: wrong for view, (wrong, _) in found.items()} == {view: [] for view in views}
    assert found[hotspots.VIEW][1]  # a coloured and a plain value share a column
    assert found["Modules"][1]
