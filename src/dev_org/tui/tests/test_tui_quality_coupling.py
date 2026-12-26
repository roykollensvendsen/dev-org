"""The Quality tab's Coupling hotspots view, reached by keys as a person reaches it (issue #3094)."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from rich.console import Console
from textual.widgets import DataTable

from dev_org.core.quality.profile import CLEAN, SETTINGS_FILE
from dev_org.tui.quality import coupling, coupling_trend, coverage, hotspots, jobs
from dev_org.tui.quality.screen import LAYERS, Explain, QualityTab
from dev_org.tui.quality.trend import NONE
from dev_org.tui.tests import number_columns
from dev_org.tui.tests.test_tui_quality_jobs import _open
from dev_org.tui.tests.test_tui_quality_modules import DOC as REAL_DOC
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

if TYPE_CHECKING:
    from pathlib import Path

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


CUTS = CLEAN.cuts["propagation"]


def _coupled(day: str, cost: float | None, upward: int = 0) -> dict[str, Any]:
    system: dict[str, Any] = {"modules": 100, "propagation_cost": cost, "upward_imports": upward}
    return {"measured_at": f"{day}T12:00:00+00:00", "commit": day, "system": system}


#: Eleven days; the seventh was not measured.
COSTS = (10.6, 10.4, 10.2, 10.0, 9.8, 9.6, None, 9.2, 9.0, 8.9, 8.8)
HISTORY = [_coupled(f"2026-12-{day:02}", cost) for day, cost in enumerate(COSTS, 1)]


def _columns_drawn(chart: str) -> set[int]:
    """The columns inside the chart's frame, from 0, that hold a mark of a line."""
    rows = chart.splitlines()
    left = next(row.index("┌") for row in rows if "┌" in row) + 1
    return {x - left for row in rows for x, mark in enumerate(row) if 0x2800 < ord(mark) <= 0x28FF}


def test_a_day_that_did_not_measure_the_propagation_cost_leaves_a_gap() -> None:
    """The line stops before the unmeasured day and starts again after it, on a scale far from 0."""
    points = coupling_trend.days(HISTORY)
    # With A's limit this high no limit line is drawn, so every mark is the cost's own.
    chart = coupling_trend.cost_chart(points, (50.0, 60.0, 70.0, 80.0), 107, 11).plain
    assert "Propagation cost in percent, last 11 days on main" in chart
    drawn = _columns_drawn(chart)
    inside = max(drawn) + 1
    gap = set(range(inside)) - drawn
    assert gap
    assert inside * 6 // 10 in gap  # the seventh of eleven days
    assert min(gap) > inside // 2 - 1  # the days before it hang together
    assert max(gap) < inside * 7 // 10 + 1
    assert "10.6┤" in chart
    assert " 8.8┤" in chart
    assert "0.0┤" not in chart


def test_days_before_the_first_measure_keep_their_place_in_the_propagation_chart() -> None:
    points = coupling_trend.days([_coupled("2026-12-01", None), *HISTORY[1:3]])
    chart = coupling_trend.cost_chart(points, (50.0, 60.0, 70.0, 80.0), 80, 11).plain
    assert "01.12" in chart
    assert min(_columns_drawn(chart)) > 30


def test_a_green_line_marks_the_limit_of_the_next_better_grade() -> None:
    """The limits come from the profile handed in: other limits move the line and the words."""
    points = coupling_trend.days(HISTORY)
    chart = coupling_trend.cost_chart(points, CUTS, 107, 11)
    assert "green: 8.0, the limit for C" in chart.plain
    row = next(row for row in chart.plain.splitlines() if "8.0┤" in row)
    assert " " not in row.partition("┤")[2].rstrip("│ ")  # the limit runs across every day
    assert "color(2)" in {str(span.style) for span in chart.spans}
    assert coupling_trend.grade_line(points, CUTS).plain == " 8.8 %, grade D, 0.8 to C"
    own = (1.0, 8.5, 9.5, 20.0)
    assert "green: 8.5, the limit for B" in coupling_trend.cost_chart(points, own, 107, 11).plain
    assert coupling_trend.grade_line(points, own).plain == " 8.8 %, grade C, 0.3 to B"


def test_the_limits_follow_the_projects_own_quality_profile(tmp_path: Path) -> None:
    assert coupling_trend.cuts_of(None) == coupling_trend.cuts_of(tmp_path) == CUTS
    settings = tmp_path / SETTINGS_FILE
    settings.parent.mkdir()
    settings.write_text("[quality.cuts]\npropagation = [1, 2, 3, 4]\n")
    assert coupling_trend.cuts_of(tmp_path) == (1.0, 2.0, 3.0, 4.0)
    settings.write_text("not a settings file")
    assert coupling_trend.cuts_of(tmp_path) == CUTS


def _grade_line(*history: dict[str, Any]) -> str:
    return coupling_trend.grade_line(coupling_trend.days(list(history)), CUTS).plain


def test_the_grade_line_says_what_holds_for_every_grade() -> None:
    assert _grade_line(_coupled("2026-12-01", 2.5)) == " 2.5 %, grade A, the best"
    assert _grade_line(_coupled("2026-12-01", 13.0)) == " 13.0 %, grade E, 1.0 to D"
    # Just over the limit never reads as there already.
    assert _grade_line(_coupled("2026-12-01", 8.04)) == " 8.0 %, grade D, under 0.1 to C"
    # A broken layer rule holds the grade at D, as the measurement gives it.
    assert _grade_line(_coupled("2026-12-01", 4.0, upward=1)) == (
        " 4.0 %, grade D, held there by imports up the layers or cycles; the cost alone gives B"
    )
    # Today is not measured: the last measured day is named, never passed off as today.
    older = _grade_line(_coupled("2026-12-01", 8.8), _coupled("2026-12-02", None))
    assert older == " 8.8 % on 01.12, grade D, 0.8 to C"
    assert _grade_line(_coupled("2026-12-01", None)) == " The propagation cost is not measured yet."


def _table_row(history: list[dict[str, Any]]) -> list[str]:
    console = Console(width=100, record=True)
    console.print(coupling_trend.table(coupling_trend.days(history)))
    return next(row for row in console.export_text().splitlines() if "propagation cost" in row).split()[2:]


def test_the_table_gives_the_propagation_cost_now_its_move_and_its_first_day() -> None:
    assert _table_row(HISTORY) == ["8.8%", "↓", "10.6%"]
    # First measured later than the history began: its own day is named.
    assert _table_row([_coupled("2026-12-01", None), *HISTORY[1:3]]) == ["10.2%", "↓", "10.4%", "(02.12)"]
    # A day without a measure is a dash, never 0.
    assert _table_row([*HISTORY[:2], _coupled("2026-12-03", None)]) == [NONE, NONE, "10.6%"]


def _shown_lines(room: int, history: list[dict[str, Any]]) -> list[str]:
    console = Console(width=120, record=True)
    console.print(coupling_trend.body({"history": history}, 120, room))
    return console.export_text().splitlines()


def test_the_coupling_trend_fits_its_room_and_keeps_the_grade_on_a_low_screen() -> None:
    for room in (12, 19, 20, 26, 27, 30, 40):
        rows = _shown_lines(room, HISTORY)
        text = "\n".join(rows)
        assert len(rows) <= max(room, coupling_trend.TABLE_LINES + 2)
        assert "8.8 %, grade D, 0.8 to C" in text
        assert ("Propagation cost in percent" in text) == (room >= 19)
        assert ("Coupling, last" in text) == (room >= 27)
    # Nothing measured yet: the counts keep the whole room.
    unmeasured = "\n".join(_shown_lines(24, [_coupled("2026-12-01", None), _coupled("2026-12-02", None)]))
    assert "not measured yet" in unmeasured
    assert "Coupling, last 2 days" in unmeasured
