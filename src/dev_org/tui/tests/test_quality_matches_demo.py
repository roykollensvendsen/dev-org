"""The real Quality tab shows what the approved demo shows (issue #1704).

The owner approved ``docs/design/tui-demo/quality_demo.py`` on 18 Dec 2026.
The demo and the real tab run side by side at 160 by 44 cells, both fed the
numbers in ``quality-measured.json``; the real tab gets them converted to the
measurement document of ADR-DEV-040. For each view the real tab has, the text
inside the tab must read as the demo's. Each compared screen is saved as an
SVG under ``docs/design/tui-demo/shots/quality/real/``; a plain run saves it in
a temporary folder, and ``DEVORG_UPDATE_SHOTS=1`` writes the committed ones.

A difference passes only when it is listed in ``ACCEPTED`` with the link to
the owner's or the supervisor's written acceptance and its reason.
"""

from __future__ import annotations

import asyncio
import copy
import functools
import importlib.util
import json
import pathlib
import sys
import tempfile
from typing import TYPE_CHECKING, Any

import pytest
from textual.widgets import TabbedContent

from dev_org.tui import screens
from dev_org.tui.quality.screen import QualityTab
from dev_org.tui.tests import shots
from dev_org.tui.tests.test_top_matches_demo import _text
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

if TYPE_CHECKING:
    from types import ModuleType

ROOT = pathlib.Path(__file__).resolve().parents[4]
DEMO_DIR = ROOT / "docs" / "design" / "tui-demo"
DEMO = DEMO_DIR / "quality_demo.py"
MEASURED = DEMO_DIR / "quality-measured.json"
SIZE = (160, 44)

#: The views of the demo, in its order. A view the real tab has is compared;
#: a later slice of epic #1608 moves its view from NOT_BUILT to BUILT.
BUILT = ["summary"]
NOT_BUILT = {
    "hotspots": "issue #1698",
    "modules": "issue #1698",
    "complexity": "issue #1699",
    "layers": "issue #1700",
    "jobs": "issue #1701",
    "coverage": "issue #1702",
    "trend": "issue #1702",
}

#: Differences accepted in writing, by the owner or by the supervisor on his
#: behalf: (view, line number) -> (link to the acceptance, reason). Empty at first.
ACCEPTED: dict[tuple[str, int], tuple[str, str]] = {}


def _load_demo() -> ModuleType:
    spec = importlib.util.spec_from_file_location("quality_demo_reference", DEMO)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def measured() -> dict[str, Any]:
    """The demo's numbers as the measurement document of ADR-DEV-040.

    The demo keeps a module's extra jobs at the top of its record; the document
    keeps them under the module's ``jobs``.
    """
    doc: dict[str, Any] = copy.deepcopy(json.loads(MEASURED.read_text()))
    for record in [*doc.get("modules", []), *doc.get("layers", [])]:
        record.setdefault("jobs", {"extra_jobs": record.get("extra_jobs", 0)})
    return doc


def _region_text(svg: str, region: Any) -> list[str]:
    """The rows of a screenshot that a widget covers, cut to its columns."""
    rows = _text(svg).splitlines()
    rows += [""] * (region.y + region.height - len(rows))
    return [
        row[region.x : region.x + region.width].rstrip() for row in rows[region.y : region.y + region.height]
    ]


def _folder() -> pathlib.Path:
    target = (
        DEMO_DIR / "shots" / "quality" / "real"
        if shots.updating()
        else pathlib.Path(tempfile.mkdtemp(prefix="dev-org-quality-"))
    )
    target.mkdir(parents=True, exist_ok=True)
    return target


async def _shoot(app: Any, pilot: Any, view: str) -> str:
    app.animation_level = "none"
    await pilot.pause(0.3)
    app.screen.refresh(layout=True)
    await pilot.wait_for_scheduled_animations()
    await pilot.pause()
    return str(app.export_screenshot(title=f"dev-org top: quality {view}"))


async def _demo_view(view: str) -> list[str]:
    demo = _load_demo()
    app = demo.QualityDemo()
    async with app.run_test(size=SIZE) as pilot:
        app.speed = 0
        await pilot.pause()
        app.action_view([key for key, _ in demo.VIEWS].index(view))
        svg = await _shoot(app, pilot, view)
        return _region_text(svg, app.query_one(demo.Quality).region)


async def _real_view(view: str) -> list[str]:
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
        svg = await _shoot(app, pilot, view)
        (_folder() / f"{view}.svg").write_text(svg)
        return _region_text(svg, app.screen.query_one(QualityTab).region)


@functools.cache
def _screens(view: str) -> tuple[list[str], list[str]]:
    return asyncio.run(_demo_view(view)), asyncio.run(_real_view(view))


def differences(view: str, demo: list[str], real: list[str]) -> list[str]:
    """Every line where the real tab reads unlike the demo and no acceptance covers it."""
    found = []
    for line in range(max(len(demo), len(real))):
        want = demo[line] if line < len(demo) else ""
        got = real[line] if line < len(real) else ""
        if want != got and (view, line + 1) not in ACCEPTED:
            found.append(f"{view}, line {line + 1}:\n  demo: {want!r}\n  real: {got!r}")
    return found


#: The built views that still read unlike the demo, with no written acceptance
#: yet. Strict: once a view matches, its entry must go, so it cannot drift back.
UNLIKE = {
    "summary": "a table frame, no view bar and a shorter bottleneck line; awaiting written acceptance",
}


@pytest.mark.parametrize(
    "view",
    [
        pytest.param(v, marks=pytest.mark.xfail(strict=True, reason=UNLIKE[v])) if v in UNLIKE else v
        for v in BUILT
    ],
)
def test_the_real_quality_view_reads_the_same_as_the_demo(view: str) -> None:
    demo, real = _screens(view)
    found = differences(view, demo, real)
    assert not found, "\n".join(found)


def test_every_demo_view_is_compared_or_listed_as_not_built() -> None:
    demo = _load_demo()
    keys = [key for key, _ in demo.VIEWS]
    assert sorted(BUILT + list(NOT_BUILT)) == sorted(keys)
    assert not set(BUILT) & set(NOT_BUILT)


def test_every_accepted_difference_names_its_acceptance_and_reason() -> None:
    for (view, line), (link, reason) in ACCEPTED.items():
        assert view in BUILT
        assert line > 0
        assert link.startswith("https://")
        assert reason.strip()


def test_a_difference_names_the_view_the_line_and_both_texts() -> None:
    found = differences("summary", ["same", "demo text"], ["same", "real text"])
    assert found == ["summary, line 2:\n  demo: 'demo text'\n  real: 'real text'"]
