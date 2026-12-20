"""The Quality tab's Coverage and Ratchet & trend views (issue #1702)."""

from __future__ import annotations

import asyncio
import gc
import time
from typing import Any

from rich.console import Console
from textual.widgets import DataTable, Static

from dev_org.tui.quality import coverage as quality_coverage
from dev_org.tui.quality import trend as quality_trend
from dev_org.tui.quality.screen import QualityTab
from dev_org.tui.tests.test_top_key_speed import ROUNDS
from dev_org.tui.tests.test_tui_quality_jobs import TO_JOBS, _open
from dev_org.tui.tests.test_tui_quality_modules import DOC, LIMIT
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

TO_COVERAGE = (*TO_JOBS, "right")
TO_TREND = (*TO_COVERAGE, "right")


def _day(day: str, noqa: int, profile: str = "clean 1") -> dict[str, Any]:
    name, version = profile.split()
    return {
        "commit": f"c{day[-2:]}000000",
        "measured_at": f"{day}T12:00:00+00:00",
        "profile": {"name": name, "version": version},
        "system": {
            "noqa": noqa,
            "over_10": 10,
            "functions": 200,
            "files_over_800": 2,
            "lines": 5000,
            "coverage": 81.5,
        },
    }


def test_the_trend_view_marks_a_profile_change() -> None:
    doc = {
        "history": [
            _day("2026-12-01", 40),
            _day("2026-12-02", 38),
            _day("2026-12-03", 38, "clean 2"),
            _day("2026-12-04", 41, "clean 2"),
        ]
    }
    assert quality_trend.changes(doc) == ["2026-12-03"]
    # The ratchet: a rise is red and broken; a fall or the same holds.
    assert quality_trend.step(38, 41).plain == "↑"
    assert quality_trend.step(40, 38).plain == "↓"
    assert quality_trend.step(38, 38).plain == "="
    assert quality_trend.ratchet(doc).plain.startswith("Ratchet broken")
    held = {"history": doc["history"][:3]}
    assert quality_trend.ratchet(held).plain == (
        "Ratchet held: switched-off rules have not risen since 2026-12-01 (40 → 38)"
    )
    # The demo's flat records read the same.
    flat = quality_trend.point({"day": "2026-12-05", "noqa": 3, "commit": "abcdef1234"})
    assert (flat["day"], flat["noqa"], flat["commit"]) == ("2026-12-05", 3, "abcdef12")


def _plain(renderable: object, width: int = 150) -> str:
    console = Console(width=width, record=True, color_system="truecolor")
    console.print(renderable)
    return console.export_text()


def test_the_trend_draws_the_demos_chart_and_small_table() -> None:
    doc = {"history": [_day("2026-12-01", 40), _day("2026-12-02", 38), _day("2026-12-03", 39)]}
    for rec in doc["history"]:
        rec["system"]["functions_over_80"] = 7
    chart = quality_trend.chart(doc, 120, 20)
    text = chart.plain
    assert "Last 3 days on main, one commit per day" in text
    assert "01.12" in text
    assert "03.12" in text
    for _, label, _ in quality_trend.LINES:
        assert label in text
    colours = {str(span.style) for span in chart.spans}
    # Purple, red and cyan in RGB, as the demo shows them: the app theme remaps named colours.
    assert {"#aa78ff", "#eb4646", "#50d2dc"} <= colours
    table = _plain(quality_trend.table(doc))
    head = table.splitlines()[0]
    assert "now" in head
    assert "last day" in head
    assert "01.12" in head
    noqa = next(line for line in table.splitlines() if "switched-off rules" in line)
    assert noqa.split()[-3:] == ["39", "↑", "40"]
    assert "share of all" in table
    assert "5.0%" in table
    # One day only: no small table yet, and the chart still draws.
    one = {"history": doc["history"][:1]}
    assert "no history yet" in _plain(quality_trend.table(one))


#: What may stand inside the plot: blank, braille dots of the three lines, and the legend.
PLOT_CELLS = {" "} | {chr(c) for c in range(0x2800, 0x2900)}


def _inside(line: str) -> str:
    """A plot row without its axis on the left and its frame on the right."""
    return line.split("│", 1)[-1].split("┤", 1)[-1].rstrip("│")


def test_the_trend_chart_fills_the_view_width_with_nothing_but_its_lines() -> None:
    doc = {"history": [_day(f"2026-12-{d:02d}", 40 - d) for d in range(1, 9)]}
    width = 148  # the view's width at 150 x 42, the size the demo is compared at
    rows = quality_trend.chart(doc, width, 22).plain.splitlines()
    assert max(len(row) for row in rows) == width  # not capped at the terminal the tests run in
    body = [_inside(row) for row in rows if row[4:5] in {"│", "┤"}]
    legend = {label for _, label, _ in quality_trend.LINES}
    strays = [row for row in body if not any(label in row for label in legend) and set(row) - PLOT_CELLS]
    assert not strays


def test_the_coverage_view_lists_the_least_covered_layers_first() -> None:
    doc = {
        "system": {"coverage": 77.0},
        "layers": [
            {"layer": "core", "coverage": 90.0},
            {"layer": "state", "coverage": None},
            {"layer": "tui", "coverage": 55.4},
        ],
    }
    rows = quality_coverage.rows(doc)
    assert [key for key, _ in rows] == ["tui", "core", "state"]
    assert [len(cells) for _, cells in rows] == [3, 3, 3]
    assert rows[0][1][2].plain == "55"
    assert {span.style for span in rows[0][1][1].spans} >= {"red"}
    assert rows[2][1][1].plain == "not measured"
    assert len(rows[0][1][1].plain) == quality_coverage.BAR
    assert "77.0%" in quality_coverage.title(doc)


def test_the_tab_reaches_coverage_and_then_the_trend() -> None:
    async def run() -> None:
        async def reader() -> dict[str, Any]:
            return DOC

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(160, 40)) as pilot:
            await _open(view, pilot)
            tab = view.screen.query_one(QualityTab)
            await pilot.press(*TO_COVERAGE)
            await pilot.pause()
            assert tab.view == quality_coverage.VIEW
            measured = [x for x in DOC.get("layers", []) if x.get("coverage") is not None]
            if measured:
                assert tab.keys[0] == min(measured, key=lambda x: x["coverage"])["layer"]
            await pilot.press("right")
            await pilot.pause()
            table = view.screen.query_one("#quality_t", DataTable)
            chart = view.screen.query_one("#quality_chart", Static)
            assert tab.view == quality_trend.VIEW
            assert not table.display
            assert chart.display
            assert "Ratchet" in str(view.screen.query_one("#quality_why").render()) or not DOC.get("history")
            await pilot.press("left")
            await pilot.pause()
            assert table.display
            assert not chart.display

    asyncio.run(run())


def test_switching_to_coverage_and_the_trend_and_moving_rows_stays_inside_a_tenth_of_a_second() -> None:
    keys = [*TO_COVERAGE, "down", "down", "end", "home", "right", "down", "down", "end", "home", "left"]

    async def run() -> list[float]:
        took: list[float] = []

        async def reader() -> dict[str, Any]:
            return DOC

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(160, 40)) as pilot:
            view.speed = 0
            await _open(view, pilot)
            for key in keys:
                cpu = time.process_time()
                await pilot.press(key)
                await pilot.pause()
                took.append(time.process_time() - cpu)
            assert view.screen.query_one(QualityTab).view == quality_coverage.VIEW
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
