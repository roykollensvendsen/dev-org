"""Pictures of the Coverage and trend views beside the approved demo's (issues #1702, #3095).

Both sides draw the demo's own numbers, ``quality-measured.json``. A plain run
saves the pictures in a temporary folder; ``DEVORG_UPDATE_SHOTS=1`` writes the
committed ones under ``docs/design/tui-demo/shots/quality/``, named in
``coverage-trend.md`` with every difference.

The Coupling trend is held to the draft approved on 22 December,
``quality_draft.py``: both sides draw ``quality-draft.json``, and the text of
the chart, the table and the line under it must read the same.
"""

from __future__ import annotations

import asyncio
import functools
import html
import importlib.util
import json
import re
import sys
from typing import TYPE_CHECKING, Any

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

if TYPE_CHECKING:
    import pathlib
    from types import ModuleType

    import pytest

#: The demo's key for each view, and the real tab's name for it.
VIEWS = {"coverage": "Coverage", "trend": "Ratchet & trend"}

#: The project screen spends two lines more around the tab than the draft does, and its head of
#: views and title takes the rest; with them given back, both charts get the same room.
TALLER = (SIZE[0], SIZE[1] + 2 + quality_head.LINES)


def _folder() -> pathlib.Path:
    target = DEMO_DIR / "shots" / "quality" if shots.updating() else shots.scratch() / "quality"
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


@functools.cache
def _load_draft() -> ModuleType:
    """The draft approved on 22 December, loaded without leaving its data path or folder behind."""
    spec = importlib.util.spec_from_file_location("quality_draft_reference", DEMO_DIR / "quality_draft.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


#: The draft's eight days' propagation cost, falling toward the next grade's limit (part of epic #1608).
PROPAGATION = (12.0, 11.4, 10.9, 10.2, 9.6, 9.2, 8.9, 8.8)


def _drafted() -> dict[str, Any]:
    """The draft's numbers as the document the tab reads: its day counts as the history keeps them."""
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
                coupling_trend.COST: cost,
            },
        }
        for day, cost in zip(draft["coupling_history"], PROPAGATION, strict=True)
    ]
    history[-1]["system"]["whole_store"] = draft["wide_store_now"]
    return {**draft, "history": history}


async def _draft_view() -> tuple[str, list[str]]:
    draft = _load_draft()
    app = draft.Draft()
    async with app.run_test(size=SIZE) as pilot:
        app.speed = 0
        await pilot.pause()
        app.action_view([key for key, _ in draft.qd.VIEWS].index("ctrend"))
        svg = await _shoot(app, pilot, "ctrend")
        return svg, _region_text(svg, app.query_one(draft.qd.Quality).region)


def _view_text(rows: list[str]) -> list[str]:
    """The view alone, from the chart's title to the files that take the whole store, spaces left out."""
    first = next(i for i, row in enumerate(rows) if "Coupling, last" in row)
    last = next(i for i, row in enumerate(rows) if "Still taking the whole store" in row)
    return ["".join(row.split()) for row in rows[first : last + 1]]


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


def _shared_table(rows: list[str]) -> list[str]:
    """The table's header, the draft's six count rows and the line under it, spaces left out.

    The coupling trend adds a propagation-cost row the approved draft has not
    yet, so that one row is left out of the comparison.
    """
    first = next(i for i, row in enumerate(rows) if "last day" in row and "now" in row)
    last = next(i for i, row in enumerate(rows) if "Still taking the whole store" in row)
    text = ["".join(row.split()) for row in rows[first : last + 1]]
    return [row for row in text if not row.startswith("propagationcost")]


def test_the_coupling_trend_reads_the_drafts_and_adds_the_propagation_cost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEVORG_QUALITY_JSON", str(DEMO_DIR / "quality-draft.json"))
    monkeypatch.setattr(sys, "path", [*sys.path])
    folder = _folder()
    svg, draft = asyncio.run(_draft_view())
    built, shown, real = asyncio.run(_real(coupling_trend.VIEW, _drafted(), TALLER))
    (folder / "demo-coupling-trend.svg").write_text(svg)
    (folder / "real-coupling-trend.svg").write_text(built)
    assert shown == coupling_trend.VIEW
    # The propagation cost, on its own chart, with its grade and the distance to the next one.
    assert any("Propagation cost" in row for row in real)
    assert any("8.8 %, grade D, 0.8 to C" in row for row in real)
    assert any("propagation cost %" in row for row in real)
    # The draft's counts chart and table still read the same under it.
    assert _shared_table(real) == _shared_table(draft)
    assert any("files taking the whole store" in row for row in real)
    # The counts chart keeps the draft's four line colours, below the cost chart's own.
    assert len(_line_colours(svg)) == len(coupling_trend.LINES)
    assert _line_colours(built)[1:] == _line_colours(svg)
    draft_help = list(_load_draft().qd.VIEW_HELP["ctrend"])
    assert tuple(draft_help) == tuple(coupling_trend.HELP[: len(draft_help)])
