"""The text of every Quality view, drawn on the approved draft's numbers (issue #4022).

The likeness gate compares main's screens with a pull request's. It never
drew the Quality tab's views, so every change to one waited for a person:
on 25.12 PR #3974, a pure move, waited two and a half hours. Each view is
now drawn here on ``docs/design/tui-demo/quality-draft.json``, the measured
document the approved draft shows, so both sides read the same numbers.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from textual.widgets import TabbedContent

from dev_org.entries.tui import screens
from dev_org.entries.tui.quality.screen import QualityTab
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import World

if TYPE_CHECKING:
    from textual.pilot import Pilot

#: The draft's measured document, in the checkout that draws the views.
DRAFT_DOC = Path(__file__).resolve().parents[4] / "docs" / "design" / "tui-demo" / "quality-draft.json"
#: The size the approved draft is compared with the real tab at.
SIZE = (160, 44)
#: The project the tab is opened for, from the demo trace.
PROJECT = "shop"
#: The first part of each view's name in the gate, ``quality-<view>@<width>``.
PREFIX = "quality-"

#: The longest the tab may take to read its document; a busy machine can need seconds.
READ_LIMIT_S = 20.0
#: How often the tab is looked at while it reads.
_LOOK_S = 0.05

#: The picture of the Coupling trend switched to propagation cost by ``d`` (issue #5214).
DECOUPLING = "Decoupling"

_NOT_A_LETTER = re.compile(r"[^a-z0-9]+")


def picture(view: str) -> str:
    """A view's picture name on a pull request: ``Layers & cycles`` becomes ``quality-layers-cycles``."""
    return f"{PREFIX}{_NOT_A_LETTER.sub('-', view.lower()).strip('-')}"


def key(view: str) -> str:
    """The gate's name for a view: ``Layers & cycles`` becomes ``quality-layers-cycles@160``."""
    return f"{picture(view)}@{SIZE[0]}"


async def _draw(doc: dict[str, Any]) -> dict[str, str]:
    async def reader() -> dict[str, Any]:
        return doc

    app: Any = DevOrgTop(World())
    app.quality_reader = reader
    pictures: dict[str, str] = {}
    async with app.run_test(size=SIZE) as pilot:
        app.speed = 0
        app.animation_level = "none"
        app.timer.pause()
        await app.push_screen(screens.ProjectScreen(PROJECT))
        await pilot.pause()
        app.screen.query_one("#tabs", TabbedContent).active = "quality"
        await _wait_for_read(pilot, app.screen.query_one(QualityTab))
        for view in QualityTab.BUILT:
            pictures[key(view)] = await _shoot(app, pilot)
            await pilot.press("right")
        if doc.get("propagation"):
            pictures[key(DECOUPLING)] = await _decoupled(app, pilot, doc["propagation"][0])
    return pictures


async def _wait_for_read(pilot: Pilot[Any], tab: QualityTab) -> None:
    """Wait until the tab holds its document, not a fixed time a busy machine may overrun (issue #5339)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + READ_LIMIT_S
    while (not tab.doc or tab.reading) and loop.time() < deadline:
        await pilot.pause(_LOOK_S)


def decoupling_doc(project: dict[str, Any]) -> dict[str, Any]:
    """What the tab reads for a project, from the draft's own days and cuts for it."""
    history = [
        {
            "measured_at": day["day"],
            "profile": {"name": project["profile"]},
            "system": {"propagation_cost": day["cost"], "modules": project["modules"]},
        }
        for day in project["history"]
    ]
    return {"history": history, "propagation_cuts": tuple(project["cuts"]), "project": project["project"]}


async def _decoupled(app: DevOrgTop, pilot: Pilot[Any], project: dict[str, Any]) -> str:
    """The Coupling trend after ``d``, one step left of the first view, on the draft's numbers."""
    tab = app.screen.query_one(QualityTab)
    tab.doc = {**tab.doc, **decoupling_doc(project)}
    await pilot.press("left", "d")
    return await _shoot(app, pilot)


async def _shoot(app: DevOrgTop, pilot: Pilot[Any]) -> str:
    await pilot.pause(0.1)
    app.screen.refresh(layout=True)
    await pilot.wait_for_scheduled_animations()
    await pilot.pause()
    return str(app.export_screenshot())


def take(doc_path: Path = DRAFT_DOC) -> dict[str, str]:
    """An SVG picture of each Quality view on the document at ``doc_path``, keyed by :func:`key`."""
    doc: dict[str, Any] = json.loads(doc_path.read_text(encoding="utf-8"))
    return asyncio.run(_draw(doc))


def take_pictures(doc_path: Path = DRAFT_DOC) -> dict[str, str]:
    """The same pictures keyed by :func:`picture`, for a pull request's before and after (issue #3395).

    Every view is drawn, so a change to any view's code changes that view's picture.
    """
    by_key = take(doc_path)
    views = (*QualityTab.BUILT, DECOUPLING)
    return {picture(view): by_key[key(view)] for view in views if key(view) in by_key}
