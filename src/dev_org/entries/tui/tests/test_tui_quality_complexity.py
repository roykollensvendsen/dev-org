"""The Quality tab's Complexity view, reached by keys as a person reaches it (issue #3303)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import pytest
from textual.widgets import DataTable

from dev_org.entries.tui.quality import complexity
from dev_org.entries.tui.quality.screen import Explain, QualityTab
from dev_org.entries.tui.tests.key_rounds import best_of_rounds
from dev_org.entries.tui.tests.test_tui_quality_jobs import _open
from dev_org.entries.tui.tests.test_tui_quality_modules import DOC
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import World

#: TUI-17: switching to the view or moving a row costs at most this much of the view's own time.
LIMIT = 0.1
#: The Complexity view is drawn fifth, after Modules, and the right arrow reaches it in that order.
TO_VIEW = ("right",) * QualityTab.BUILT.index(complexity.VIEW)


def _row(table: DataTable[Any], i: int) -> list[str]:
    return [cell.plain for cell in table.get_row_at(i)]


def test_the_complexity_view_joins_complex_long_and_wide_functions() -> None:
    wide = {"name": "wide", "file": "src/a.py", "cc": 2, "body": 8, "args": 7, "flags": 1}
    doc = {**DOC, "most_args": [wide, DOC["worst_functions"][0]]}

    async def run() -> None:
        async def reader() -> dict[str, Any]:
            return doc

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(120, 40)) as pilot:
            await _open(view, pilot)
            await pilot.press(*TO_VIEW)
            await pilot.pause()
            tab = view.screen.query_one(QualityTab)
            table = view.screen.query_one("#quality_t", DataTable)
            assert tab.view == complexity.VIEW
            headers = [c.label.plain for c in table.columns.values()]
            assert headers == ["\N{BLACK DOWN-POINTING TRIANGLE}CC", *(c[0] for c in complexity.COLUMNS[1:])]
            first = DOC["worst_functions"][0]
            assert _row(table, 0) == [
                str(first["cc"]), str(first["body"]), str(first["args"]), str(first["flags"]),
                first["name"], complexity.place(first),
            ]  # fmt: skip
            assert not complexity.place(first).startswith(complexity.PREFIX)
            # The most complex, the longest and the widest, each once, opened sorted on CC.
            names = [_row(table, i)[4] for i in range(table.row_count)]
            listed = (*DOC["worst_functions"], *DOC["longest_functions"], wide)
            assert sorted(names) == sorted({f["name"] for f in listed})
            ccs = [int(_row(table, i)[0]) for i in range(table.row_count)]
            assert ccs == sorted(ccs, reverse=True)
            shown = [_row(table, i) for i in range(table.row_count)]
            assert ["2", "8", "7", "1", "wide", "src/a.py"] in shown
            head = str(view.screen.query_one("#quality_head").render())
            assert f"The worst functions of {DOC['system']['functions']:,}" in head
            assert table.virtual_size.width <= table.size.width  # every column fits 120 columns
            await pilot.press("s")  # 's' sorts on the next column, the body lines
            await pilot.pause()
            assert next(iter(table.columns.values())).label.plain == "CC"
            bodies = [int(_row(table, i)[1]) for i in range(table.row_count)]
            assert bodies == sorted(bodies, reverse=True)
            await pilot.press("question_mark")
            await pilot.pause()
            assert isinstance(view.screen, Explain)
            assert view.screen.view == complexity.VIEW
            assert "at CC 10 or less" in complexity.explain(DOC)

    asyncio.run(run())


def test_a_value_over_the_limit_is_red_and_over_the_ideal_yellow() -> None:
    # The demo's colours: CC red over 20, yellow over ADR-DEV-040's limit of 10; a body red over
    # the limit of 40, yellow over 20; arguments red over 5, yellow over 3; any flag yellow, none dim.
    red = complexity.cells({"name": "f", "file": "a.py", "cc": 21, "body": 41, "args": 6, "flags": 2})
    yellow = complexity.cells({"name": "f", "file": "a.py", "cc": 11, "body": 21, "args": 4, "flags": 1})
    plain = complexity.cells({"name": "f", "file": "a.py", "cc": 10, "body": 20, "args": 3, "flags": 0})
    assert [str(c.style) for c in red[:4]] == ["red", "red", "red", "yellow"]
    assert [str(c.style) for c in yellow[:4]] == ["yellow"] * 4
    assert [str(c.style) for c in plain[:4]] == ["", "", "", "dim"]
    unread = complexity.cells({"name": "f", "file": "a.py", "cc": 3, "body": None, "args": None})
    assert [c.plain for c in unread[1:4]] == [complexity.NONE] * 3
    assert complexity.title({}) == complexity.EMPTY
    assert complexity.rows({}) == []


def test_the_complexity_pictures_sit_beside_the_demo_with_every_difference_named() -> None:
    shots = Path(__file__).parents[5] / "docs" / "design" / "tui-demo" / "shots" / "quality"
    page = (shots / "complexity.md").read_text()
    for name in ("demo-complexity.svg", "real-complexity.svg", "real-complexity-explain.svg"):
        assert name in page
        assert (shots / name).is_file()
    assert "worst&#160;functions" in (shots / "real-complexity.svg").read_text()
    assert "## Every difference" in page


@pytest.mark.speed
def test_the_complexity_view_answers_within_100_ms() -> None:
    keys = [*TO_VIEW, "down", "down", "end", "home", "down", "right", "left"]

    async def run() -> list[float]:
        took: list[float] = []

        async def reader() -> dict[str, Any]:
            return DOC

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(140, 40)) as pilot:
            view.speed = 0
            await _open(view, pilot)
            for key in keys:
                cpu = time.process_time()
                await pilot.press(key)
                await pilot.pause()
                took.append(time.process_time() - cpu)
            assert view.screen.query_one(QualityTab).view == complexity.VIEW
        return took

    best = best_of_rounds(run, LIMIT)
    slow = {f"{i}:{keys[i]}": round(t, 3) for i, t in enumerate(best) if t >= LIMIT}
    assert not slow, f"keys over {LIMIT} s: {slow}"
