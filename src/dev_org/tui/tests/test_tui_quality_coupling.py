"""The Quality tab's Coupling hotspots view, reached by keys as a person reaches it (issue #3094)."""

from __future__ import annotations

import asyncio
from typing import Any

from rich.console import Console
from textual.widgets import DataTable

from dev_org.core.quality.profile import CLEAN
from dev_org.tui.quality import coupling, coupling_trend, coverage, hotspots, jobs
from dev_org.tui.quality.screen import LAYERS, Explain, QualityTab
from dev_org.tui.tests import number_columns
from dev_org.tui.tests.test_tui_quality_jobs import _open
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


def test_numbers_line_up_in_the_other_quality_views() -> None:
    views = (hotspots.VIEW, "Modules", LAYERS, jobs.VIEW, coverage.VIEW)
    found = _drawn(REAL_DOC, views)
    assert {view: wrong for view, (wrong, _) in found.items()} == {view: [] for view in views}
    assert found[hotspots.VIEW][1]  # a coloured and a plain value share a column
    assert found["Modules"][1]


def _coupled(day: str, cost: float | None, modules: int) -> dict[str, Any]:
    system: dict[str, Any] = {"modules": modules, "propagation_cost": cost}
    return {"measured_at": f"{day}T12:00:00+00:00", "commit": day, "system": system}


def test_the_coupling_trend_shows_the_propagation_cost_on_its_own_scale() -> None:
    """The propagation cost the grade rests on: its own chart, its grade and its table row."""
    history = [
        _coupled("2026-12-01", 10.6, 90),
        _coupled("2026-12-02", 9.8, 100),
        _coupled("2026-12-03", 9.2, 110),
        _coupled("2026-12-04", 8.8, 120),
    ]
    points = coupling_trend.days(history)
    chart = coupling_trend.cost_chart(points, 80, 9)
    # The propagation cost sits on its own chart, with the counts nowhere near it.
    assert "Propagation cost, last 4 days on main" in chart.plain
    assert "propagation cost" in chart.plain
    # The grade line reads the limits from the quality profile: 8.8 is D, 0.8 below C's 8.
    assert CLEAN.cuts["propagation"] == coupling_trend.PROP_CUTS
    assert coupling_trend.grade_line(points).plain == " 8.8 %, grade D, 0.8 to C"
    # The table row gives the value now, the move and the value on the first day, a percent with one decimal.
    console = Console(width=80, record=True)
    console.print(coupling_trend.table(points))
    rows = console.export_text().splitlines()
    assert any("propagation cost" in row and "8.8%" in row and "10.6%" in row for row in rows)


def test_a_day_that_did_not_measure_the_propagation_cost_leaves_a_gap() -> None:
    """A day without a value is a gap, never a 0: the chart draws no point there."""
    history = [
        _coupled("2026-12-01", 10.0, 90),
        _coupled("2026-12-02", None, 100),
        _coupled("2026-12-03", 9.5, 110),
    ]
    points = coupling_trend.days(history)
    # The missing day reads None, not 0.
    assert [p["propagation_cost"] for p in points] == [10.0, None, 9.5]
    chart = coupling_trend.cost_chart(points, 60, 9)
    assert "Propagation cost, last 3 days on main" in chart.plain
    assert "not measured yet" not in chart.plain  # some days did measure it


def test_the_grade_line_names_the_next_better_grade_or_the_best() -> None:
    """A's are best; every other grade names the next better one and how far away it is."""
    assert coupling_trend.grade_line(coupling_trend.days([_coupled("2026-12-01", 2.5, 90)])).plain == (
        " 2.5 %, grade A (best)"
    )
    points = coupling_trend.days([_coupled("2026-12-01", 13.0, 90)])
    assert coupling_trend.grade_line(points).plain == " 13.0 %, grade E, 1.0 to D"
