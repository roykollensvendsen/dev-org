"""The Quality tab's Complexity view lists the worst functions (issue #1699)."""

from __future__ import annotations

import asyncio
import gc
import json
import time
from pathlib import Path
from typing import Any

from textual.widgets import DataTable, Static

from dev_org.tui import screens
from dev_org.tui.quality import complexity
from dev_org.tui.quality.screen import QualityTab
from dev_org.tui.tests.test_top_key_speed import ROUNDS
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

#: dev-org's own kept quality document, the real data the recorded screens draw.
DOC: dict[str, Any] = json.loads(Path(screens.__file__).with_name("shots_quality.json").read_text())
#: TUI-17: switching to the view or moving a row costs at most this much of the view's own time.
LIMIT = 0.1
#: As many big functions as main kept on 20 Dec 2026 (260), in main's own shape, for the timing.
MAIN_SIZED: dict[str, Any] = {
    **{k: v for k, v in DOC.items() if k not in ("worst_functions", "longest_functions", "most_args")},
    "big_functions": [
        {"module": f"m{i % 40}", "name": f"f{i}", "complexity": 11 + i % 50, "body_lines": i % 90}
        | {"arguments": i % 8}
        for i in range(260)
    ],
}


async def _open_complexity(pilot: Any, view: Any) -> None:
    await view.push_screen(screens.ProjectScreen("shop"))
    await pilot.pause()
    for _ in range(5):
        await pilot.press("tab")
    await pilot.pause(0.4)


def test_the_complexity_view_joins_complex_long_and_wide_functions() -> None:
    wide = {"name": "wide", "file": "src/dev_org/a.py", "line": 3, "cc": 2, "body": 25, "args": 7, "flags": 2}
    doc = {
        **DOC,
        "most_args": [wide, DOC["worst_functions"][0]],
    }

    async def run() -> None:
        async def reader() -> dict[str, Any]:
            return doc

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(140, 40)) as pilot:
            await _open_complexity(pilot, view)
            tab = view.screen.query_one(QualityTab)
            await pilot.press("right", "right")
            await pilot.pause()
            assert tab.view == "Complexity"
            table = view.screen.query_one("#quality_t", DataTable)
            labels = [c.label.plain for c in table.columns.values()]
            assert labels == ["CC", "body", "args", "flags", "function", "where"]
            # Each function once: the worst, the longest and the widest together.
            listed = [*DOC["worst_functions"], *DOC["longest_functions"]]
            places = {(f["file"], f["line"]) for f in listed}
            assert table.row_count == len(places) + 1 == len(set(tab.keys))
            first = table.get_row_at(0)
            assert first[4].plain == DOC["worst_functions"][0]["name"]
            assert first[5].plain == "tui/screens.py:69"
            assert str(first[0].style) == "red"  # CC 54, over the graded 20
            last = table.get_row_at(table.row_count - 1)
            assert [c.plain for c in last] == ["2", "25", "7", "2", "wide", "a.py:3"]
            assert [str(c.style) for c in last[:4]] == ["", "yellow", "red", "yellow"]
            head = str(view.screen.query_one("#quality_head", Static).render())
            assert f"The worst functions of {DOC['system']['functions']:,}" in head
            why = str(view.screen.query_one("#quality_why", Static).render())
            assert "at 10 or less" in why
            assert "over 20" in why
            assert f"{DOC['system']['too_big']} functions with CC over 10" in why
            await pilot.press("right")
            await pilot.pause()
            assert tab.view == "Summary"

    asyncio.run(run())


def test_a_function_is_coloured_against_the_ideal_and_the_graded_limit() -> None:
    calm = complexity.cells({"name": "f", "file": "x.py", "line": 1, "cc": 10, "body": 20, "args": 3})
    assert [str(c.style) for c in calm[:4]] == ["", "", "", "dim"]
    over = complexity.cells({"name": "f", "file": "x.py", "line": 1, "cc": 11, "length": 41, "args": 4})
    assert [c.plain for c in over[:3]] == ["11", "41", "4"]
    assert [str(c.style) for c in over[:3]] == ["yellow", "red", "yellow"]
    assert "No functions measured" in complexity.spread({}).plain


def test_the_complexity_view_draws_the_big_functions_main_keeps() -> None:
    # Main's kept document lists big functions by module, without line or flags.
    big = [
        {"module": "tui", "name": "draw", "complexity": 12, "body_lines": 30, "arguments": 2},
        {"module": "tui", "name": "draw", "complexity": 25, "body_lines": 90, "arguments": 6},
        {"module": "core", "name": "long", "complexity": 4, "body_lines": 85, "arguments": 1},
    ]
    system = {"functions": 100, "over_10": 2, "over_20": 1, "cc_mean": 3.1, "cc_max": 25}
    doc = {"big_functions": big, "system": system}
    listed = complexity.rows(doc)
    assert [key for key, _ in listed] == ["tui.draw#0", "tui.draw#1", "core.long#2"]
    first = [c.plain for c in listed[0][1]]
    assert first == ["25", "90", "6", "\u2013", "draw", "tui"]
    assert [str(c.style) for c in listed[0][1][:4]] == ["red", "red", "red", "dim"]
    text = complexity.spread(doc).plain
    assert "Mean 3.1, max 25." in text  # main keeps no median, so none is drawn
    assert "flags are not measured yet" in text
    assert "3 functions listed with CC over 10" in text


def test_switching_to_the_complexity_view_and_moving_its_rows_stays_inside_a_tenth_of_a_second() -> None:
    keys = ["right", "right", "down", "down", "end", "home", "down", "right", "left"]

    async def run() -> list[float]:
        took: list[float] = []

        async def reader() -> dict[str, Any]:
            return MAIN_SIZED

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(140, 40)) as pilot:
            view.speed = 0
            await _open_complexity(pilot, view)
            for key in keys:
                cpu = time.process_time()
                await pilot.press(key)
                await pilot.pause()
                took.append(time.process_time() - cpu)
            assert view.screen.query_one(QualityTab).view == "Complexity"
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
