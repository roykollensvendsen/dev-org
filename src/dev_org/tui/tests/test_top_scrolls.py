"""Every table in dev-org top scrolls to its last row (issue #1231, part of issue #1134).

A stand-in board of 60 ready issues is too long for a 120 by 40 screen. Down,
End and Page Down must each bring the cursor to row 60 and scroll the table so
that row shows; Up, Page Up and Home bring it back. The key bar names the keys.
"""

from __future__ import annotations

import asyncio
import pathlib
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from textual.pilot import Pilot
from textual.widgets import DataTable, TabbedContent

from dev_org.tui import detail, screens, sections
from dev_org.tui.top import DevOrgTop
from dev_org.tui.widgets import Table
from dev_org.tui.world import Issue, World

ROWS = 60
SIZE = (120, 40)


def _world() -> World:
    world = World()
    world.issues = [i for i in world.issues if i.project != "shop"]
    world.issues += [Issue("shop", 1000 + k, f"stand-in issue {k + 1}", "ready", prio=2) for k in range(ROWS)]
    world.sessions = [s for s in world.sessions if s.project != "shop"]
    return world


def _visible(table: DataTable[Any]) -> bool:
    """The cursor row lies inside the part of the table that is drawn."""
    top = table.scroll_y
    height = table.scrollable_content_region.height - table.header_height
    return top <= table.cursor_row < top + height


Steps = Callable[[Pilot[Any]], Awaitable[None]]


def _run(steps: Steps) -> tuple[int, bool, float, str]:
    async def go() -> tuple[int, bool, float, str]:
        app: Any = DevOrgTop(_world())
        async with app.run_test(size=SIZE) as pilot:
            app.speed = 0
            await pilot.pause()
            await app.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            await pilot.press("tab")  # from Now to Board
            await pilot.pause()
            assert app.screen.query_one("#tabs", TabbedContent).active == "board"
            table = app.screen.query_one("#board_t", DataTable)
            assert table.has_focus
            assert table.row_count == ROWS
            await steps(pilot)
            await pilot.pause()
            app.screen.refresh_all()  # the screen redraws every second; the cursor must stay put
            await pilot.pause()
            footer = " ".join(
                f"{b.binding.key_display or b.binding.key} {b.binding.description}"
                for b in app.screen.active_bindings.values()
                if b.binding.show
            )
            return table.cursor_row, _visible(table), table.scroll_y, footer

    return asyncio.run(go())


def _keys(*keys: str, times: int = 1) -> Steps:
    async def press(pilot: Pilot[Any]) -> None:
        for _ in range(times):
            await pilot.press(*keys)

    return press


def test_down_reaches_row_60() -> None:
    row, shown, scrolled, _ = _run(_keys("down", times=ROWS - 1))
    assert row == ROWS - 1
    assert shown
    assert scrolled > 0


def test_end_reaches_row_60() -> None:
    row, shown, scrolled, _ = _run(_keys("end"))
    assert row == ROWS - 1
    assert shown
    assert scrolled > 0


def test_page_down_reaches_row_60() -> None:
    row, shown, _, _ = _run(_keys("pagedown", times=10))
    assert row == ROWS - 1
    assert shown


@pytest.mark.parametrize(
    ("back", "expected"),
    [(("home",), 0), (("up",), ROWS - 2), (("pageup",) * 10, 0)],
)
def test_up_page_up_and_home_come_back(back: tuple[str, ...], expected: int) -> None:
    row, shown, _, _ = _run(_keys("end", *back))
    assert row == expected
    assert shown


def test_the_key_bar_names_the_scrolling_keys() -> None:
    _, _, _, footer = _run(_keys())
    assert "↑↓ row" in footer
    assert "PgUp/PgDn screen" in footer
    assert "Home/End first/last" in footer


def test_every_table_in_top_is_the_scrolling_table() -> None:
    for module in (screens, sections, detail):
        assert module.__file__ is not None
        source = pathlib.Path(module.__file__).read_text(encoding="utf-8")
        assert "DataTable(id=" not in source, module.__name__
    assert issubclass(Table, DataTable)
