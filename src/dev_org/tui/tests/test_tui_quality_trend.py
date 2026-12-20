"""The Quality tab's Coverage and Ratchet & trend views (issue #1702)."""

from __future__ import annotations

import asyncio
import gc
import time
from typing import Any

from textual.widgets import DataTable

from dev_org.tui.quality import trend as quality_trend
from dev_org.tui.quality.screen import QualityTab
from dev_org.tui.tests.test_top_key_speed import ROUNDS
from dev_org.tui.tests.test_tui_quality_jobs import _open
from dev_org.tui.tests.test_tui_quality_modules import DOC, LIMIT
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

#: From the Summary, right four times reaches Coverage, five times Ratchet & trend.
TO_COVERAGE = ("right",) * 4
TO_TREND = ("right",) * 5


def _day(day: str, noqa: int, version: int = 1, over_10: int = 30) -> dict[str, Any]:
    return {
        "commit": f"c{day}",
        "measured_at": f"2026-12-{day}T10:00:00+00:00",
        "profile": {"name": "dev-org", "version": version},
        "system": {"grade": "C", "noqa": noqa, "over_10": over_10, "files_over_800": 2, "lines": 50000},
    }


HISTORY = [_day("15", 8), _day("16", 7), _day("16", 6), _day("17", 6, version=2), _day("18", 7, version=2)]


def test_the_trend_view_marks_a_profile_change() -> None:
    rows = quality_trend.trend_rows(HISTORY)
    # One row per day, the newest first: the 16th keeps its last commit only.
    assert [cells[0].plain for _, cells in rows] == ["18.12", "17.12", "16.12", "15.12"]
    by_day = {cells[0].plain: cells for _, cells in rows}
    assert by_day["16.12"][2].plain == "6"
    # The day the quality profile changed is marked, and only that day.
    marked = [day for day, cells in by_day.items() if cells[8].plain.startswith("◆")]
    assert marked == ["17.12"]
    # The ratchet holds while switched-off rules do not rise, and breaks when they do.
    assert by_day["17.12"][7].plain == "held"
    assert by_day["18.12"][7].plain == "broken"
    assert by_day["15.12"][7].plain == quality_trend.NONE
    assert "broken" in quality_trend.trend_title(HISTORY)
    assert "held" in quality_trend.trend_title(HISTORY[:4])
    assert "no history" in quality_trend.trend_title(HISTORY[:1])


def test_coverage_lists_the_least_covered_modules_first() -> None:
    doc = {
        "system": {"coverage": 81.2},
        "modules": [
            {"module": "a", "layer": "core", "lines": 100, "coverage": 90.0},
            {"module": "b", "layer": "tui", "lines": 900, "coverage": 55.5},
            {"module": "c", "layer": "tui", "lines": 50, "coverage": None},
        ],
    }
    rows = quality_trend.least_covered(doc)
    assert [key for key, _ in rows] == ["b", "a"]
    assert rows[0][1][3].plain == "55.5%"
    assert str(rows[0][1][3].style) == "red"
    assert "81.2%" in quality_trend.coverage_title(doc)
    assert "not measured" in quality_trend.coverage_title({})


def test_the_tab_shows_both_views_from_the_document_and_its_history() -> None:
    doc = {**DOC, "history": HISTORY}

    async def run() -> None:
        async def reader() -> dict[str, Any]:
            return doc

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(160, 40)) as pilot:
            await _open(view, pilot)
            tab = view.screen.query_one(QualityTab)
            await pilot.press(*TO_COVERAGE)
            await pilot.pause()
            assert tab.view == quality_trend.COVERAGE
            measured = [m for m in DOC["modules"] if m.get("coverage") is not None]
            assert len(tab.keys) == len(measured)
            await pilot.press("right")
            await pilot.pause()
            assert tab.view == quality_trend.TREND
            table = view.screen.query_one("#quality_t", DataTable)
            assert table.row_count == 4
            assert "Ratchet & trend" in str(view.screen.query_one("#quality_head").render())

    asyncio.run(run())


def test_switching_to_the_trend_views_and_moving_a_row_stays_inside_a_tenth_of_a_second() -> None:
    doc = {**DOC, "history": HISTORY}
    keys = [*TO_COVERAGE, "down", "down", "end", "home", "right", "down", "down", "left", "right"]

    async def run() -> list[float]:
        took: list[float] = []

        async def reader() -> dict[str, Any]:
            return doc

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
            assert view.screen.query_one(QualityTab).view == quality_trend.TREND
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
    timings = {f"{i}:{keys[i]}": round(t, 3) for i, t in enumerate(best)}
    assert len(timings) == len(keys)
    slow = {f"{i}:{keys[i]}": round(t, 3) for i, t in enumerate(best) if t >= LIMIT}
    assert not slow, f"keys over {LIMIT} s: {slow}"
