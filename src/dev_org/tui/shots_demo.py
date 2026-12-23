"""Pictures of the approved Quality demo, to stand beside a pull request's own (issue #3395).

The demo is a program of its own under ``docs/``, kept as the owner approved
it. It is loaded from its file and drawn on the same fixed document as the
real tab, so a difference between two pictures is a difference in the view.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.tui import shots_tabs, shots_views

if TYPE_CHECKING:
    from types import ModuleType

#: The top of the checkout this code runs from.
ROOT = Path(__file__).resolve().parents[3]


def _load(path: Path) -> ModuleType:
    """The demo's module, run from its file."""
    spec = importlib.util.spec_from_file_location("dev_org_quality_demo", path)
    if spec is None or spec.loader is None:
        msg = f"the approved demo cannot be loaded from {path}"
        raise RuntimeError(msg)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclasses and widgets look their module up by name
    spec.loader.exec_module(module)
    return module


async def take(size: tuple[int, int]) -> dict[str, str]:
    """An SVG picture of each view of the demo, named as the real tab's picture of that view."""
    demo: Any = _load(ROOT / shots_views.QUALITY_DEMO)  # its names are known only once it runs
    demo.DATA = shots_tabs.QUALITY_DOC
    pictures: dict[str, str] = {}
    app = demo.QualityDemo()
    async with app.run_test(size=size) as pilot:
        app.animation_level = "none"
        for index, (_, title) in enumerate(demo.VIEWS):
            app.action_view(index)
            await pilot.pause()
            await pilot.wait_for_scheduled_animations()
            await pilot.pause()
            pictures[shots_views.quality_name(title)] = app.export_screenshot(title=f"approved demo: {title}")
    return pictures
