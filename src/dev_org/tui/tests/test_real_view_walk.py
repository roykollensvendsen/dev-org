"""Every key pressed on the real view, from every screen the owner starts on (issue #1366).

On 17 December the owner's first use of ``dev-org top`` crashed three times on
Enter, each time because a screen read a field only the demo's world carries.
The tests that pressed keys all used the demo world. This walk runs the view
the way ``dev-org top`` runs it, over worlds built from recorded traces, and
fails on any exception with the keys that led to it.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest
from textual.widgets import DataTable

from dev_org.tui.tests import real_trace_fixture
from dev_org.tui.top import DevOrgTop

if TYPE_CHECKING:
    from textual.pilot import Pilot

#: Rows pressed per table, at most.
ROWS = 20
#: The project screen's tabs: Now, Board, Flow, History, Where, Settings.
TABS = 6
#: The keys pressed after the rows: back, next table or tab, help and close, each section.
AFTER = ["escape", "tab", "question_mark", "escape", "1", "2", "3", "4", "5", "6"]


class Walk:
    """One run of the view, keeping the keys pressed so a crash names its path."""

    def __init__(self, app: DevOrgTop, pilot: Pilot[None]) -> None:
        self.app = app
        self.pilot = pilot
        self.path: list[str] = []

    def check(self) -> None:
        error = getattr(self.app, "_exception", None)
        if error is not None:
            msg = f"crash after keys {' '.join(self.path)}: {error!r}"
            raise AssertionError(msg) from error

    async def press(self, *keys: str) -> None:
        for key in keys:
            self.path.append(key)
            try:
                await self.pilot.press(key)
                await self.pilot.pause()
            except Exception as error:
                error.add_note(f"crash after keys {' '.join(self.path)}")
                raise
            self.check()

    async def back_to(self, depth: int) -> None:
        while len(self.app.screen_stack) > depth:
            await self.press("escape")


def _tables(app: DevOrgTop) -> list[DataTable[Any]]:
    """The tables on the current screen the cursor can reach."""
    return [t for t in app.screen.query(DataTable) if t.can_focus and t.display and t.visible]


async def _start(walk: Walk, tabs: int | None) -> int:
    """Go to the starting screen: the org screen, or a project's tab; returns its stack depth."""
    await walk.pilot.pause(0.2)
    if tabs is not None:
        await walk.press("enter", *["tab"] * tabs)
    return len(walk.app.screen_stack)


async def _walk(world_name: str, tabs: int | None) -> list[str]:
    world = real_trace_fixture.world(world_name)
    # As `dev-org top` runs it: real data read again, never simulated forward.
    app = DevOrgTop(world, refresh=lambda: real_trace_fixture.world(world_name))
    pressed: list[str] = []
    async with app.run_test(size=(170, 45)) as pilot:
        walk = Walk(app, pilot)
        depth = await _start(walk, tabs)
        names = [t.id or "" for t in _tables(app)]
        for name in names:
            rows = min(app.screen.query_one(f"#{name}", DataTable).row_count, ROWS)
            for row in range(rows):
                start = len(walk.path)
                table = app.screen.query_one(f"#{name}", DataTable)
                table.focus()
                table.move_cursor(row=row)
                walk.path.append(f"[{name} row {row}]")
                await walk.press("enter")
                await walk.back_to(depth)
                pressed.append(" ".join(walk.path[start:]))
        await walk.press(*AFTER)
        pressed.append(" ".join(walk.path))
    return pressed


STARTS = [None, *range(TABS)]


@pytest.mark.parametrize("world_name", list(real_trace_fixture.TRACES))
@pytest.mark.parametrize("tabs", STARTS, ids=["org", *[f"tab{n}" for n in range(TABS)]])
def test_every_key_on_the_real_view_opens_without_a_crash(world_name: str, tabs: int | None) -> None:
    pressed = asyncio.run(_walk(world_name, tabs))
    assert pressed, "the walk pressed keys"
