"""Pictures of the Coverage and trend views beside the approved demo's (issues #1702, #3095).

Both sides draw the demo's own numbers, ``quality-measured.json``. A plain run
saves the pictures in a temporary folder; ``DEVORG_UPDATE_SHOTS=1`` writes the
committed ones under ``docs/design/tui-demo/shots/quality/``, named in
``coverage-trend.md`` with every difference.

The Coupling trend, built on the draft approved on 22 December,
``quality_draft.py``, adds the propagation cost the coupling grade rests on
(epic #1608): its own chart, its grade line and a table row. Both sides draw
``quality-draft.json``, so the pictures read the same numbers.
"""

from __future__ import annotations

import asyncio
import html
import json
import pathlib
import re
import tempfile
from typing import Any

from textual.widgets import TabbedContent

from dev_org.tui import quality_head, screens
from dev_org.tui.quality import coupling_trend
from dev_org.tui.quality.screen import QualityTab
from dev_org.tui.tests import shots
from dev_org.tui.tests.test_quality_matches_demo import (
    DEMO_DIR,
    SIZE,
    _load_demo,
    _region_text,
    _shoot,
    measured,
)
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

#: The demo's key for each view, and the real tab's name for it.
VIEWS = {"coverage": "Coverage", "trend": "Ratchet & trend"}

#: The project screen spends two lines more around the tab than the draft does, and its head of
#: views and title takes the rest; with them given back, both charts get the same room.
TALLER = (SIZE[0], SIZE[1] + 2 + quality_head.LINES)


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


async def _real(name: str, doc: dict[str, Any], size: tuple[int, int] = SIZE) -> tuple[str, str, list[str]]:

    async def reader() -> dict[str, Any]:
        return doc

    app: Any = DevOrgTop(World())
    app.quality_reader = reader
    async with app.run_test(size=size) as pilot:
        app.speed = 0
        await app.push_screen(screens.ProjectScreen("shop"))
        await pilot.pause()
        app.screen.query_one("#tabs", TabbedContent).active = "quality"
        await pilot.pause(0.3)
        tab = app.screen.query_one(QualityTab)
        for _ in range(len(tab.BUILT)):
            if tab.view == name:
                break
            tab.action_view(1)
        svg = await _shoot(app, pilot, name)
        return svg, tab.view, _region_text(svg, tab.region)


def test_the_coverage_and_trend_views_are_pictured_beside_the_demo() -> None:
    folder = _folder()
    for view, name in VIEWS.items():
        demo = asyncio.run(_demo(view))
        real, shown, _ = asyncio.run(_real(name, measured()))
        (folder / f"demo-{view}.svg").write_text(demo)
        (folder / f"real-{view}.svg").write_text(real)
        assert shown == name
        assert real.startswith("<svg")


#: The propagation cost the coupling grade rests on, per day, trending down (epic #1608).
COSTS = (10.6, 10.2, 9.9, 9.6, 9.3, 9.1, 9.0, 8.8)


def _drafted() -> dict[str, Any]:
    """The draft's numbers as the document the tab reads: its day counts and propagation cost."""
    draft: dict[str, Any] = json.loads((DEMO_DIR / "quality-draft.json").read_text())
    history = [
        {
            "measured_at": f"{day['day']}T12:00:00+00:00",
            "commit": day["commit"],
            "system": {
                "whole_store": ["x.py"] * day["wide_store"],
                "sdp_clear": day["sdp_clear"],
                "zone_of_pain": ["x"] * day["pain"],
                "upward_imports": day["upward"],
                "modules_in_cycles": day["cycles"],
                "modules": day["modules"],
                "propagation_cost": cost,
            },
        }
        for day, cost in zip(draft["coupling_history"], COSTS, strict=True)
    ]
    history[-1]["system"]["whole_store"] = draft["wide_store_now"]
    return {**draft, "history": history}


def _view_text(rows: list[str]) -> str:
    """The view alone, from the propagation chart's title to the files that take the whole store."""
    first = next(i for i, row in enumerate(rows) if "Propagation cost, last" in row)
    last = next(i for i, row in enumerate(rows) if "Still taking the whole store" in row)
    return "".join(rows[first : last + 1])


def _line_colours(svg: str) -> list[str]:
    """The colour of each line of the chart, top to bottom, from the marks before the names of the lines."""
    fills = dict(re.findall(r"\.(\S+-r\d+) { fill: (#\w+)", svg))
    return [fills[name] for name in re.findall(r'<text class="(\S+)"[^>]*>⢕⢕', svg)]


#: One piece of text in a picture: its colour's name, its line, and what it says.
PIECE = r'<text class="(\S+)" x="[\d.]+" y="([\d.]+)"[^>]*>([^<]*)</text>'


def _chart_pieces(svg: str) -> list[tuple[str, str]]:
    """Each piece of text in the chart's rows, from its top line to its bottom one, with its colour."""
    fills = dict(re.findall(r"\.(\S+-r\d+) { fill: (#\w+)", svg))
    pieces = [
        (float(y), fills.get(name, ""), html.unescape(text)) for name, y, text in re.findall(PIECE, svg)
    ]
    top = min(y for y, _, text in pieces if "┌" in text)
    bottom = max(y for y, _, text in pieces if "└" in text)
    return [(colour, text) for y, colour, text in pieces if top < y < bottom]


def _strays(svg: str) -> list[str]:
    """Marks in the chart that are neither a line's colour nor set on their own cell.

    A mark after a run of blanks in one piece of text is placed by the viewer's font, not by its
    cell, and lands inside the chart (the white '│' beside the lines, issue #3095).
    """
    colours = set(_line_colours(svg))
    found = []
    for colour, text in _chart_pieces(svg):
        braille = any(0x2800 <= ord(mark) <= 0x28FF for mark in text)
        if braille and colour not in colours:
            found.append(f"{colour}: {text}")
        if re.search(r"\s{2,}\S", text):
            found.append(f"after blanks: {text.strip()}")
    return found


def test_the_coupling_chart_holds_no_stray_marks() -> None:
    built, _, _ = asyncio.run(_real(coupling_trend.VIEW, _drafted(), TALLER))
    assert _chart_pieces(built)
    assert _strays(built) == []


def test_the_coupling_trend_shows_the_propagation_cost_beside_the_counts() -> None:
    """The propagation cost the grade rests on: its own chart, its grade line and its table row."""
    folder = _folder()
    built, shown, real = asyncio.run(_real(coupling_trend.VIEW, _drafted(), TALLER))
    (folder / "real-coupling-trend.svg").write_text(built)
    assert shown == coupling_trend.VIEW
    text = _view_text(real)
    # The propagation cost is on its own chart, and the grade line reads the profile's limits.
    assert "Propagation cost, last 8 days on main" in text
    assert "8.8 %, grade D, 0.8 to C" in text
    assert "8.8%" in text
    assert any("propagation cost" in row for row in real)
    assert any("files taking the whole store" in row for row in real)
    assert any("Coupling, last 8 days on main" in row for row in real)
