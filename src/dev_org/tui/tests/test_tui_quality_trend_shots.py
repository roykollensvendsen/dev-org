"""Pictures of the Coverage and Ratchet & trend views beside the approved demo's (issue #1702).

Both sides draw the demo's own numbers, ``quality-measured.json``. A plain run
saves the pictures in a temporary folder; ``DEVORG_UPDATE_SHOTS=1`` writes the
committed ones under ``docs/design/tui-demo/shots/quality/``, named in
``coverage-trend.md`` with every difference.
"""

from __future__ import annotations

import asyncio
import pathlib
import tempfile
from typing import Any

from textual.widgets import TabbedContent

from dev_org.tui import screens
from dev_org.tui.quality.screen import QualityTab
from dev_org.tui.tests import shots
from dev_org.tui.tests.test_quality_matches_demo import DEMO_DIR, SIZE, _load_demo, _shoot, measured
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

#: The demo's key for each view, and the real tab's name for it.
VIEWS = {"coverage": "Coverage", "trend": "Ratchet & trend"}


def _folder() -> pathlib.Path:
    target = (
        DEMO_DIR / "shots" / "quality"
        if shots.updating()
        else pathlib.Path(tempfile.mkdtemp(prefix="dev-org-quality-"))
    )
    target.mkdir(parents=True, exist_ok=True)
    return target


async def _demo(view: str) -> str:
    demo = _load_demo()
    app = demo.QualityDemo()
    async with app.run_test(size=SIZE) as pilot:
        app.speed = 0
        await pilot.pause()
        app.action_view([key for key, _ in demo.VIEWS].index(view))
        return await _shoot(app, pilot, view)


async def _real(view: str) -> tuple[str, str]:
    doc = measured()

    async def reader() -> dict[str, Any]:
        return doc

    app: Any = DevOrgTop(World())
    app.quality_reader = reader
    async with app.run_test(size=SIZE) as pilot:
        app.speed = 0
        await app.push_screen(screens.ProjectScreen("shop"))
        await pilot.pause()
        app.screen.query_one("#tabs", TabbedContent).active = "quality"
        await pilot.pause(0.3)
        tab = app.screen.query_one(QualityTab)
        for _ in range(len(tab.BUILT)):
            if tab.view == VIEWS[view]:
                break
            tab.action_view(1)
        return await _shoot(app, pilot, view), tab.view


def test_the_coverage_and_trend_views_are_pictured_beside_the_demo() -> None:
    folder = _folder()
    for view, name in VIEWS.items():
        demo = asyncio.run(_demo(view))
        real, shown = asyncio.run(_real(view))
        (folder / f"demo-{view}.svg").write_text(demo)
        (folder / f"real-{view}.svg").write_text(real)
        assert shown == name
        assert real.startswith("<svg")
