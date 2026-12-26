"""Pictures of the Stats tab at 120x38, saved beside the demo's (issue #1449).

The Merges chart is photographed as bars and as the estimated-rate curve,
under ``docs/design/tui-demo/shots/real/`` when ``DEVORG_UPDATE_SHOTS=1``
is set (a temporary folder otherwise, issue #1947), so a person can lay each one
beside the demo's ``stats-1-merges-bars.png`` and ``stats-1-merges-curve.png``.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from textual.widgets import TabbedContent

from dev_org.commands import stats as stats_cmd
from dev_org.tui import screens, shots_stats
from dev_org.tui import stats as stats_tab
from dev_org.tui.tests import shots as picture_folder
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

NOW = datetime(2026, 12, 17, 14, 32, tzinfo=UTC)
MINUTES_AGO = (2, 20, 70, 75, 130, 200, 260, 265, 270, 400, 520, 700, 820, 1000, 1200, 1300)


def test_the_stats_tab_is_photographed_as_bars_and_as_a_curve() -> None:
    times = [NOW - timedelta(minutes=m) for m in MINUTES_AGO]

    async def reader(window: str) -> dict[str, object]:
        return stats_cmd.stats_document(times, [], now=NOW, window=window)

    async def go() -> dict[str, str]:
        view: Any = DevOrgTop(World())
        view.stats_reader = reader
        shots: dict[str, str] = {}
        async with view.run_test(size=(120, 38)) as pilot:
            view.speed = 0
            view.animation_level = "none"
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            view.screen.query_one("#tabs", TabbedContent).active = "stats"
            await pilot.pause(stats_tab.READ_AFTER_S + 0.3)
            shots["bars"] = view.export_screenshot(title="dev-org top: stats, merges as bars")
            await pilot.press("v")
            await pilot.pause(0.2)
            shots["curve"] = view.export_screenshot(title="dev-org top: stats, merges as a curve")
        return shots

    shots = asyncio.run(go())
    target = picture_folder.folder()
    for name, svg in shots.items():
        assert "Merges" in svg
        (target / f"stats-1-merges-{name}.svg").write_text(svg)
    assert shots["bars"] != shots["curve"]


def test_the_pull_request_picture_shows_two_models_delivering() -> None:
    """A Stats document of a day when two models delivered is pictured for the PR."""
    pictures = shots_stats.take()
    name = shots_stats.picture("PRs by model")
    assert name in pictures
    svg = pictures[name].lower()
    assert "claude-code/sonnet" in svg
    assert "opencode/deepseek" in svg
    assert "merged" in svg
