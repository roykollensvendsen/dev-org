"""Pictures of each chart of the Stats tab, for a pull request (issue #3395).

The tab's own picture shows only its first chart, bars per hour, so a pull
request that changed another chart, or the curve that ``v`` shows, said no
screen changed. Each chart is drawn here on the fixed Stats document of
:mod:`dev_org.entries.tui.shots_tabs`, named ``stats-<chart>``, and the first chart's
curve as ``stats-merges-curve``.
"""

from __future__ import annotations

import asyncio
import re
from typing import TYPE_CHECKING, Any

from textual.widgets import TabbedContent

from dev_org.entries.tui import screens, shots_tabs, stats
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import World

if TYPE_CHECKING:
    from textual.pilot import Pilot

#: The size of every pull request picture, as :data:`dev_org.tui.shots.SIZE`.
SIZE = (120, 35)
#: The first part of each chart's picture name.
PREFIX = "stats-"
_NOT_A_LETTER = re.compile(r"[^a-z0-9]+")


def picture(chart: str, *, curve: bool = False) -> str:
    """A chart's picture name: ``PRs by state`` becomes ``stats-prs-by-state``."""
    name = PREFIX + _NOT_A_LETTER.sub("-", chart.lower()).strip("-")
    return f"{name}-curve" if curve else name


async def _shoot(app: DevOrgTop, pilot: Pilot[Any], chart: str) -> str:
    await pilot.pause(0.1)
    app.screen.refresh(layout=True)
    await pilot.wait_for_scheduled_animations()
    await pilot.pause()
    return str(app.export_screenshot(title=f"dev-org top: {shots_tabs.PROJECT}, stats, {chart}"))


async def _draw() -> dict[str, str]:
    app: Any = DevOrgTop(World())
    shots_tabs.fix_readers(app)
    pictures: dict[str, str] = {}
    async with app.run_test(size=SIZE) as pilot:
        app.speed = 0
        app.animation_level = "none"
        app.timer.pause()
        await app.push_screen(screens.ProjectScreen(shots_tabs.PROJECT))
        await pilot.pause()
        app.screen.query_one("#tabs", TabbedContent).active = "stats"
        await pilot.pause(stats.READ_AFTER_S + 0.3)
        tab = app.screen.query_one(stats.StatsTab)
        # The first chart's bars are the tab's own picture already.
        for index, chart in enumerate(stats.CHARTS[1:], start=1):
            tab.action_chart(index)
            pictures[picture(chart)] = await _shoot(app, pilot, chart)
        tab.action_chart(0)
        tab.action_toggle_view()
        first = stats.CHARTS[0]
        pictures[picture(first, curve=True)] = await _shoot(app, pilot, f"{first}, curve")
    return pictures


def take() -> dict[str, str]:
    """An SVG picture of each Stats chart but the first, and of the first chart's curve."""
    return asyncio.run(_draw())
