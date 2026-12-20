"""A picture of the Hotspots view at 120 columns beside the approved demo's (issue #2181).

Both sides draw the demo's own numbers, ``quality-measured.json``; the built
tab reads the demo's first day as its kept history. A plain run saves the
pictures in a temporary folder; ``DEVORG_UPDATE_SHOTS=1`` writes the committed
ones under ``docs/design/tui-demo/shots/quality/``, named in ``hotspots.md``.
"""

from __future__ import annotations

import asyncio
import pathlib
import tempfile
from typing import Any

from textual.widgets import Static, TabbedContent

from dev_org.tui import screens
from dev_org.tui.quality import hotspots
from dev_org.tui.quality.screen import QualityTab
from dev_org.tui.tests import shots
from dev_org.tui.tests.test_quality_matches_demo import DEMO_DIR, _load_demo, _shoot, measured
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

#: The terminal the pictures are taken in: 120 columns, as the issue asks.
SIZE = (120, 44)


def _folder() -> pathlib.Path:
    target = (
        DEMO_DIR / "shots" / "quality"
        if shots.updating()
        else pathlib.Path(tempfile.mkdtemp(prefix="dev-org-quality-"))
    )
    target.mkdir(parents=True, exist_ok=True)
    return target


def history_first(doc: dict[str, Any]) -> dict[str, Any]:
    """The demo's first measured day, kept as the history's first record keeps it."""
    modules = {
        str(h["module"]): {"lines": h["lines_before"], "over_10": h["findings_before"]}
        for h in doc.get("hotspots", [])
        if h.get("lines_before")
    }
    return {"day": str(doc.get("hotspots_before") or ""), "modules": modules}


async def _demo() -> str:
    demo = _load_demo()
    app = demo.QualityDemo()
    async with app.run_test(size=SIZE) as pilot:
        app.speed = 0
        await pilot.pause()
        app.action_view([key for key, _ in demo.VIEWS].index("hotspots"))
        return await _shoot(app, pilot, "hotspots")


async def _real() -> tuple[str, str, str]:
    doc = measured()
    doc["history_first"] = history_first(doc)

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
            if tab.view == hotspots.VIEW:
                break
            tab.action_view(1)
        why = str(app.screen.query_one("#quality_why", Static).render())
        return await _shoot(app, pilot, "hotspots"), tab.view, why


def test_the_hotspots_view_is_pictured_at_120_columns_beside_the_demo() -> None:
    folder = _folder()
    demo = asyncio.run(_demo())
    real, shown, why = asyncio.run(_real())
    (folder / "demo-hotspots.svg").write_text(demo)
    (folder / "real-hotspots.svg").write_text(real)
    assert shown == hotspots.VIEW
    assert real.startswith("<svg")
    assert "04.12" in real
    assert why.startswith(" System ")
    assert "bottleneck" in why
