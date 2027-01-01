"""Pictures of each view of the approved Quality demo, to stand beside a pull request's (issue #3395).

A pull request that changes a Quality view waits for a person to compare it
with ``docs/design/tui-demo/quality_demo.py``, the demo the owner approved.
On 23.12 that meant drawing the demo by hand. Each of the demo's views is
drawn here at the size of :mod:`dev_org.entries.tui.shots_views`, and named
``demo-`` and the view's picture name, so the pull request's comment can
show the demo beside the view.

The demo is a script, not a module of the package, so it is loaded from its
file; a checkout without it draws no demo pictures.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.entries.tui import shots_views

if TYPE_CHECKING:
    from types import ModuleType

#: The approved demo, in the checkout that draws the pictures.
DEMO = Path(__file__).resolve().parents[4] / "docs" / "design" / "tui-demo" / "quality_demo.py"
#: The draft's kept picture of dev-org's decoupling (issue #5213), below the demo's own folder.
DECOUPLING_SHOT = Path("shots", "quality", "draft-decoupling-dev-org.svg")
#: The first part of a demo picture's name; the rest is the view's own picture name.
PREFIX = "demo-"


def name(view: str) -> str:
    """The demo picture's name for a view: ``Complexity`` becomes ``demo-quality-complexity``."""
    return PREFIX + shots_views.picture(view)


def _load(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location("quality_demo_shots", path)
    if spec is None or spec.loader is None:
        msg = f"the demo at {path} cannot be loaded"
        raise ImportError(msg)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


async def _draw(demo: ModuleType) -> dict[str, str]:
    app: Any = demo.QualityDemo()
    pictures: dict[str, str] = {}
    async with app.run_test(size=shots_views.SIZE) as pilot:
        app.animation_level = "none"
        await pilot.pause()
        for index, (_key, view) in enumerate(demo.VIEWS):
            app.action_view(index)
            await pilot.pause(0.1)
            await pilot.wait_for_scheduled_animations()
            await pilot.pause()
            pictures[name(view)] = str(app.export_screenshot())
    return pictures


def take(path: Path = DEMO) -> dict[str, str]:
    """An SVG picture of each view of the demo at ``path``, keyed by :func:`name`; none without it."""
    if not path.exists():
        return {}
    pictures = asyncio.run(_draw(_load(path)))
    draft = path.parent / DECOUPLING_SHOT
    if draft.exists():
        pictures[name(shots_views.DECOUPLING)] = draft.read_text(encoding="utf-8")
    return pictures
