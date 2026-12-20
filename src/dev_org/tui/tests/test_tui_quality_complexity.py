"""The Quality tab's Complexity view lists the worst functions together (issue #1699, TUI-13)."""

from __future__ import annotations

import asyncio
import gc
import itertools
import time
from typing import Any

from textual.widgets import DataTable

from dev_org.tui import screens
from dev_org.tui.quality import complexity as quality_complexity
from dev_org.tui.quality.screen import COMPLEXITY, Explain, QualityTab
from dev_org.tui.tests.test_top_key_speed import LOADED_BUDGET, PAUSE, ROUNDS
from dev_org.tui.tests.test_tui_quality_modules import DOC as KEPT
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

#: TUI-17: switching to the view or moving a row costs at most this much of the view's own time.
LIMIT = 0.1
#: Main's form of the document: big functions by module, with no file, line or flags,
#: as many as main kept at 11f2725b (260).
MAIN: dict[str, Any] = {
    **{k: v for k, v in KEPT.items() if k not in ("worst_functions", "longest_functions", "most_args")},
    "system": {k: v for k, v in KEPT["system"].items() if k not in ("too_big", "cc_median", "flag_args")},
    "big_functions": [
        {
            "module": f"m{i % 29}",
            "name": f"f{i}",
            "complexity": 11 + i % 58,
            "body_lines": 10 + (i * 7) % 300,
            "arguments": i % 24,
        }
        for i in range(260)
    ],
}
ALL_LISTED = quality_complexity.MOST_COMPLEX + quality_complexity.LONGEST + quality_complexity.MOST_ARGS


def _cells(**f: int) -> list[Any]:
    return quality_complexity.cells(quality_complexity.function(f))


def _plain(cells: list[Any]) -> list[str]:
    return [cell.plain for cell in cells]


def _styles(cells: list[Any]) -> list[str]:
    return [str(cell.style) for cell in cells]


async def _open_complexity(pilot: Any, view: Any) -> QualityTab:
    """Open the project, Tab to Quality, wait for the document, and step right twice."""
    await view.push_screen(screens.ProjectScreen("shop"))
    await pilot.pause()
    for _ in range(5):
        await pilot.press("tab")
    await pilot.pause(0.4)
    await pilot.press("right", "right")
    await pilot.pause()
    tab: QualityTab = view.screen.query_one(QualityTab)
    return tab


def _demo_rows_join_the_three_lists() -> None:
    listed = KEPT["worst_functions"] + KEPT["longest_functions"]
    keys = [key for key, _ in quality_complexity.rows(KEPT)]
    assert len(keys) == len({(f["file"], f["line"]) for f in listed})
    first = dict(quality_complexity.rows(KEPT))[keys[0]]
    assert _plain(first) == ["54", "111", "1", "0", "OrgScreen.update_body", "tui/screens.py:69"]
    assert _styles(first)[:4] == ["red", "red", "", "dim"]


def _main_rows_take_the_worst_of_each_measure() -> None:
    rows = quality_complexity.rows(MAIN)
    functions = quality_complexity.functions(MAIN)
    big = MAIN["big_functions"]
    assert max(f["cc"] for f in functions) == max(f["complexity"] for f in big)
    assert max(f["body"] for f in functions) == max(f["body_lines"] for f in big)
    assert max(f["args"] for f in functions) == max(f["arguments"] for f in big)
    assert len(rows) <= ALL_LISTED
    # Main keeps no file or flag count: the place is the module, and flags a dash.
    assert _plain(rows[0][1])[3] == quality_complexity.NONE
    assert _plain(rows[0][1])[5].startswith("m")


def _colours_follow_the_ideal_and_the_graded_limit() -> None:
    ideal = _cells(cc=10, body=20, args=3, flags=0)
    over = _cells(cc=11, body=21, args=4, flags=1)
    limit = _cells(cc=21, body=41, args=6, flags=2)
    assert _styles(ideal)[:4] == ["", "", "", "dim"]
    assert _styles(over)[:4] == ["yellow", "yellow", "yellow", "yellow"]
    assert _styles(limit)[:3] == ["red", "red", "red"]


def _the_spread_bar_and_the_count_too_big() -> None:
    s = KEPT["system"]
    lines = quality_complexity.spread(KEPT).splitlines()
    assert f"{s['functions'] - s['over_10']:,} at 10 or less" in lines[0]
    assert f"{s['over_10'] - s['over_20']:,} 11-20" in lines[0]
    assert f"{s['over_20']:,} over 20" in lines[0]
    assert f"[red]{s['too_big']:,}[/red] functions are too big" in lines[2]
    # Main keeps no count of its own, so the view counts the big functions it kept.
    assert "at least [red]" in quality_complexity.spread(MAIN)


def test_the_complexity_view_joins_complex_long_and_wide_functions() -> None:
    _demo_rows_join_the_three_lists()
    _main_rows_take_the_worst_of_each_measure()
    _colours_follow_the_ideal_and_the_graded_limit()
    _the_spread_bar_and_the_count_too_big()
    asyncio.run(_walk_the_view(MAIN))


async def _walk_the_view(doc: dict[str, Any]) -> None:
    async def reader() -> dict[str, Any]:
        return doc

    view: Any = DevOrgTop(World())
    view.quality_reader = reader
    async with view.run_test(size=(140, 40)) as pilot:
        tab = await _open_complexity(pilot, view)
        table = view.screen.query_one("#quality_t", DataTable)
        assert tab.view == COMPLEXITY
        assert "most paths, longest, most arguments" in str(view.screen.query_one("#quality_head").render())
        assert [c.label.plain for c in table.columns.values()][:2] == ["▼CC", "body"]
        cc = [int(table.get_row_at(i)[0].plain) for i in range(table.row_count)]
        assert cc == sorted(cc, reverse=True)
        assert "functions are too big" in str(view.screen.query_one("#quality_why").render())
        await _sort_and_explain(pilot, view, table)


async def _sort_and_explain(pilot: Any, view: Any, table: DataTable[Any]) -> None:
    await pilot.press("s")
    await pilot.pause()
    body = [int(table.get_row_at(i)[1].plain) for i in range(table.row_count)]
    assert body == sorted(body, reverse=True)
    await pilot.press("question_mark")
    await pilot.pause()
    assert isinstance(view.screen, Explain)
    assert view.screen.view == COMPLEXITY
    await pilot.press("escape")
    await pilot.pause()


def test_switching_to_the_complexity_view_and_moving_its_rows_stays_inside_a_tenth_of_a_second() -> None:
    keys = ["right", "right", "down", "down", "end", "home", "s", "S", "down", "left", "right"]

    async def run() -> list[float]:
        took: list[float] = []

        async def reader() -> dict[str, Any]:
            return MAIN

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
            assert view.screen.query_one(QualityTab).view == COMPLEXITY
        return took

    best = _best_of_rounds(run)
    slow = {f"{i}:{keys[i]}": round(t, 3) for i, t in enumerate(best) if t >= LIMIT}
    assert not slow, f"keys over {LIMIT} s: {slow}"


def _best_of_rounds(run: Any) -> list[float]:
    """Each key's least CPU time over the rounds; a still-slow key gets more rounds, within a budget."""
    best: list[float] = []
    deadline = time.monotonic() + LOADED_BUDGET
    for round_ in itertools.count():
        if round_ >= ROUNDS * 2 and time.monotonic() > deadline:
            break
        if round_ >= ROUNDS * 2:
            time.sleep(PAUSE)
        gc.collect()
        gc.disable()
        try:
            took = asyncio.run(run())
        finally:
            gc.enable()
        best = [min(a, b) for a, b in zip(best, took, strict=True)] if best else took
        if all(t < LIMIT for t in best):
            break
    return best
