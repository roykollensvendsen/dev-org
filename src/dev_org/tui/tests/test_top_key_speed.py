"""dev-org top leaves its tables alone when nothing changed (issue #1356).

After issue #1339 the world was quick to build, but every refresh still rebuilt
each table and restyled the screen. This test counts the rebuilds on the
recorded trace of issue #1339.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from textual.widgets import DataTable

from dev_org.tui import command, widgets
from dev_org.tui.tests.test_top_live_refresh import NOW, _write_big
from dev_org.tui.top import DevOrgTop
from dev_org.tui.trace_tail import TraceTail

if TYPE_CHECKING:
    import pathlib


def _app(tmp_path: pathlib.Path) -> DevOrgTop:
    trace = tmp_path / "follow.jsonl"
    _write_big(trace, 300_000)
    tail = TraceTail(trace)
    return DevOrgTop(command.world_from(tail, NOW), refresh=lambda: command.world_from(tail, NOW))


def _refills(app: DevOrgTop) -> int:
    return sum(widgets.refills(t) for t in app.screen.query(DataTable))


async def _settle(app: DevOrgTop) -> None:
    """Wait until the background refresh is done and the screen drew the new world."""
    for _ in range(500):
        if not app.refreshing:
            break
        await asyncio.sleep(0.01)
    _draw(app)


def _draw(app: DevOrgTop) -> None:
    """Draw the shown screen from the world as it is now."""
    screen = app.screen
    assert isinstance(screen, widgets.Base)
    screen.refresh_all()


def test_five_refreshes_without_new_lines_refill_no_table(tmp_path: pathlib.Path) -> None:
    app = _app(tmp_path)

    async def run() -> tuple[int, int]:
        async with app.run_test(size=(160, 50)) as pilot:
            await pilot.pause()
            _draw(app)
            before = _refills(app)
            assert before > 0, "the first draw filled the tables"
            for _ in range(5):
                app.tick()
                await _settle(app)
                await pilot.pause()
            return before, _refills(app)

    before, after = asyncio.run(run())
    assert after == before, f"{after - before} tables were refilled with nothing new"
