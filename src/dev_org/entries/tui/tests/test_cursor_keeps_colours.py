"""The table cursor keeps the colours of the row it marks (issue #1650).

Red means a failed check, yellow a wait. The row cursor used to paint its
whole row in one light colour and hide them; now each cell keeps its own
colour, and the cursor marks its row with the background alone.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from rich.color import Color
from rich.text import Text
from textual.app import App, ComposeResult

from dev_org.entries.tui import screens
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.widgets import Table
from dev_org.entries.tui.world import World

if TYPE_CHECKING:
    from textual.strip import Strip


class _OneTable(App[None]):
    def compose(self) -> ComposeResult:
        yield Table(id="t", cursor_type="row")

    def on_mount(self) -> None:
        table = self.query_one(Table)
        table.add_columns("check", "state")
        table.add_row("lint", Text("FAILED", style="red"))
        table.add_row("tests", Text("FAILED", style="red"))
        table.focus()


def _cell(strip: Strip, word: str) -> Any:
    """The style the table drew a word with."""
    return next(seg.style for seg in strip if word in seg.text)


def _rows() -> tuple[Strip, Strip]:
    async def go() -> tuple[Strip, Strip]:
        app = _OneTable()
        async with app.run_test(size=(40, 6)) as pilot:
            await pilot.pause()
            table = app.query_one(Table)
            assert table.cursor_row == 0
            # Line 0 is the header; lines 1 and 2 are the two rows.
            return table.render_line(1), table.render_line(2)

    return asyncio.run(go())


def test_a_red_cell_stays_red_under_the_row_cursor() -> None:
    cursor_row, other_row = _rows()
    on_cursor = _cell(cursor_row, "FAILED")
    assert on_cursor.color == Color.parse("red")
    assert on_cursor.color == _cell(other_row, "FAILED").color


def test_the_cursor_row_still_has_its_own_background() -> None:
    cursor_row, other_row = _rows()
    assert _cell(cursor_row, "FAILED").bgcolor != _cell(other_row, "FAILED").bgcolor
    assert _cell(cursor_row, "lint").bgcolor != _cell(other_row, "tests").bgcolor


def test_the_now_and_board_tables_of_the_view_keep_cell_colours() -> None:
    async def go() -> dict[str, str]:
        app: Any = DevOrgTop(World())
        async with app.run_test(size=(120, 40)) as pilot:
            app.speed = 0
            await pilot.pause()
            await app.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            return {t.id or "": t.cursor_foreground_priority for t in app.screen.query(Table)}

    seen = asyncio.run(go())
    assert {"now_t", "board_t"} <= set(seen)
    assert set(seen.values()) == {"renderable"}
