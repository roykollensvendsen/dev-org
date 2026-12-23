"""The Quality tab's Complexity view, reached by keys as a person reaches it (issue #3303)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest
from textual.widgets import DataTable

from dev_org.tui.quality import complexity
from dev_org.tui.quality.screen import Explain, QualityTab
from dev_org.tui.tests.key_rounds import best_of_rounds
from dev_org.tui.tests.test_tui_quality_jobs import _open
from dev_org.tui.tests.test_tui_quality_modules import DOC
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

#: TUI-17: switching to the view or moving a row costs at most this much of the view's own time.
LIMIT = 0.1
#: Left from the Summary wraps round to the last view built, the Complexity view.
TO_VIEW = ("left",)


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
            assert headers == [label for label, _ in complexity.COLUMNS]
            first = DOC["worst_functions"][0]
            assert _row(table, 0) == [
                str(first["cc"]), str(first["body"]), str(first["args"]), str(first["flags"]),
                first["name"], f"{first['file']}:{first['line']}",
            ]  # fmt: skip
            # The most complex, then the longest, then the widest; a function listed twice shows once.
            names = [_row(table, i)[4] for i in range(table.row_count)]
            joined = [f["name"] for f in (*DOC["worst_functions"], *DOC["longest_functions"])]
            assert names == [*dict.fromkeys(joined), "wide"]
            assert _row(table, table.row_count - 1) == ["2", "8", "7", "1", "wide", "src/a.py"]
            assert complexity.TITLE in str(view.screen.query_one("#quality_head").render())
            assert table.virtual_size.width <= table.size.width  # every column fits 120 columns
            await pilot.press("question_mark")
            await pilot.pause()
            assert isinstance(view.screen, Explain)
            assert view.screen.view == complexity.VIEW

    asyncio.run(run())


def test_a_value_over_the_limit_is_red_and_over_the_ideal_yellow() -> None:
    # ADR-DEV-040: too big over complexity 10, a body over 40 lines, over 5 arguments; the ideal is half.
    red = complexity.cells({"name": "f", "file": "a.py", "cc": 11, "body": 41, "args": 6, "flags": 2})
    yellow = complexity.cells({"name": "f", "file": "a.py", "cc": 10, "body": 21, "args": 4, "flags": 1})
    plain = complexity.cells({"name": "f", "file": "a.py", "cc": 5, "body": 20, "args": 3, "flags": 0})
    assert [str(c.style) for c in red[:4]] == ["red"] * 4
    assert [str(c.style) for c in yellow[:4]] == ["yellow"] * 4
    assert [str(c.style) for c in plain[:4]] == [""] * 4
    unread = complexity.cells({"name": "f", "file": "a.py", "cc": 3, "body": None, "args": None})
    assert [c.plain for c in unread[1:4]] == [complexity.NONE] * 3
    assert complexity.title({}) == complexity.EMPTY
    assert complexity.rows({}) == []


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
