"""Hotspots says who already works on a module, as the approved draft draws it (issue #3096).

The owner approved ``docs/design/tui-demo/quality_draft.py`` on 22 December
2026. The draft and the real Quality tab are drawn side by side, both fed the
draft's own numbers, and every line of the table must read the same.
"""

from __future__ import annotations

import argparse
import asyncio
import functools
import html
import importlib.util
import json
import re
import sys
from typing import TYPE_CHECKING, Any

from textual.widgets import DataTable

from dev_org.follow import module_work
from dev_org.tui import command, screens
from dev_org.tui.quality import hotspots
from dev_org.tui.quality.screen import QualityTab
from dev_org.tui.quality.table import QualityTable
from dev_org.tui.tests.test_quality_matches_demo import DEMO_DIR, SIZE, _folder, _shoot
from dev_org.tui.tests.test_top_matches_demo import CELL
from dev_org.tui.tests.test_tui_quality import _chars
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

if TYPE_CHECKING:
    from types import ModuleType

    import pytest

DATA = DEMO_DIR / "quality-draft.json"
COUNTS = ("issues", "attempts", "merged", "failed", "conflicts")


@functools.cache
def _draft() -> ModuleType:
    """The approved draft, importing the approved demo beside it and reading the draft's numbers."""
    spec = importlib.util.spec_from_file_location("quality_draft_reference", DEMO_DIR / "quality_draft.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _numbers() -> dict[str, Any]:
    return dict(json.loads(DATA.read_text(encoding="utf-8")))


def _document() -> dict[str, Any]:
    """The draft's hotspots as the measurement document the real tab draws, without the work."""
    draft = _numbers()
    spots = draft["hotspots"]
    return {
        "system": draft["system"],
        "modules": [
            {
                "module": h["module"],
                "lines": h["lines"],
                "over_10": h["findings"],
                "changes": h["changes"],
            }
            for h in spots
        ],
        "deliveries": {h["module"]: {name: h.get(name, 0) for name in COUNTS} for h in spots},
        "history_first": {"day": "", "modules": {}},
    }


def _placed(svg: str, region: Any) -> list[str]:
    """A widget's rows out of a screenshot, each piece of text put at the column it is drawn at."""
    rows: dict[float, str] = {}
    pieces = re.findall(r'<text [^>]*x="([0-9.]+)" y="([0-9.]+)" textLength="[0-9.]+"[^>]*>([^<]*)<', svg)
    for x, y, chars in pieces:
        row = rows.get(float(y), "").ljust(round(float(x) / CELL))
        rows[float(y)] = row + html.unescape(chars).replace("\xa0", " ")
    return [rows[y][region.x : region.right] for y in sorted(rows)]


def _table_lines(lines: list[str]) -> list[str]:
    """The table's header and rows out of a screen's lines, without the frame or scroll bar."""
    bare = [
        line.strip(" \u2502\u2503\u2581\u2582\u2583\u2584\u2585\u2586\u2587\u2588\u258e\u258a")
        for line in lines
    ]
    start = next(i for i, line in enumerate(bare) if line.startswith("#") and "module" in line)
    rows = [line for line in bare[start + 1 :] if line[:1].isdigit()]
    return [bare[start], *rows]


async def _draft_screen(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    draft = _draft()
    monkeypatch.setattr(draft.qd, "DATA", DATA)
    app = draft.Draft()
    async with app.run_test(size=SIZE) as pilot:
        app.speed = 0
        await pilot.pause()
        app.action_view([key for key, _ in draft.qd.VIEWS].index("hotspots"))
        svg = await _shoot(app, pilot, "hotspots")
        return _placed(svg, app.query_one(draft.qd.Quality).region)


async def _until(pilot: Any, ready: Any) -> None:
    for _ in range(200):
        if ready():
            break
        await pilot.pause(0.05)
    assert ready(), "the tab never drew what it read"


async def _open_hotspots(app: Any, pilot: Any) -> QualityTab:
    """Walk to the Hotspots view as the owner does: onto the tab, then Right."""
    app.speed = 0
    await app.push_screen(screens.ProjectScreen("shop"))
    await pilot.pause()
    for _ in range(5):
        await pilot.press("tab")
    tab: QualityTab = app.screen.query_one(QualityTab)
    await _until(pilot, lambda: tab.doc)
    await pilot.press("right")
    assert tab.view == hotspots.VIEW
    return tab


async def _read_document() -> dict[str, Any]:
    return _document()


async def _real_screen() -> list[str]:
    app: Any = DevOrgTop(World())
    app.quality_reader = _read_document
    app.work_reader = lambda: _numbers()["work"]
    async with app.run_test(size=SIZE) as pilot:
        tab = await _open_hotspots(app, pilot)
        await _until(pilot, lambda: "work" in tab.doc)
        svg = await _shoot(app, pilot, "hotspots")
        (_folder() / "hotspots.svg").write_text(svg)
        return _placed(svg, tab.region)


def test_the_hotspots_screen_reads_the_same_as_the_approved_draft(monkeypatch: pytest.MonkeyPatch) -> None:
    draft = _table_lines(asyncio.run(_draft_screen(monkeypatch)))
    real = _table_lines(asyncio.run(_real_screen()))
    shown = min(len(draft), len(real))  # the two screens leave a different height for the table
    assert shown > 20
    assert draft[0].endswith("work")
    assert real[:shown] == draft[:shown]


def test_a_right_aligned_number_is_drawn_as_textual_draws_it() -> None:
    async def go() -> None:
        app: Any = DevOrgTop(World())
        app.quality_reader = _read_document
        async with app.run_test(size=SIZE) as pilot:
            await _open_hotspots(app, pilot)
            table = app.screen.query_one(QualityTable)
            style = table.rich_style
            for col, column in enumerate(table.ordered_columns):
                width = column.get_render_width(table)
                pre, post = table.cell_styles(1, col, style, cursor=False, hover=False)
                ours = table.draw_line(table.get_row_at(1)[col], width, pre, post)
                theirs = vars(DataTable)["_render_cell"](table, 1, col, style, width)
                assert _chars([ours]) == _chars(theirs), col

    asyncio.run(go())


def test_each_row_shows_its_strongest_work_in_the_drafts_words_and_colours() -> None:
    work = {
        "a": [{"issue": 1, "state": "working", "pr": None}, {"issue": 2, "state": "pr", "pr": 9}],
        "b": [{"issue": 3, "state": "pr", "pr": 8}],
        "c": [{"issue": n, "state": "ready", "pr": None} for n in (6, 5, 4)],
        "d": [{"issue": 7, "state": "merged", "pr": 10}],
    }
    modules = [{"module": name, "over_10": 1, "lines": 10} for name in "abcde"]
    cells = {key: row[-1] for key, row in hotspots.rows({"modules": modules, "work": work})}
    words = {name: cell.plain for name, cell in cells.items()}
    assert words == {
        "a": "\u25b6#1 PR #9",
        "b": "PR #8",
        "c": "#6 #5 +1",
        "d": "\u2713#7",
        "e": "\u2013",
    }
    for name, cell in cells.items():
        drawn = _draft().work_cell({"work": work}, name)
        assert (cell.plain, cell.style, cell.spans) == (drawn.plain, drawn.style, drawn.spans)
    assert cells["a"].spans[0].style == "bold yellow"


def test_the_help_explains_the_work_column_in_the_drafts_words() -> None:
    words = dict(_draft().qd.VIEW_HELP["hotspots"])["work"]
    assert words in " ".join(hotspots.EXPLAIN.split())
    assert "cleanup " not in hotspots.EXPLAIN.split("chg", 1)[1]


def test_the_work_arrives_after_the_rows_and_an_unread_board_never_looks_like_no_work() -> None:
    answers: list[Any] = [None, {}, {"agents": [{"issue": 5, "state": "ready", "pr": None}]}]
    asked: list[int] = []

    def read_work() -> Any:
        asked.append(1)
        return answers[len(asked) - 1]

    async def go() -> list[str]:
        app: Any = DevOrgTop(World())
        app.quality_reader = _read_document
        app.work_reader = read_work
        seen = []
        async with app.run_test(size=SIZE) as pilot:
            tab = await _open_hotspots(app, pilot)
            table = tab.query_one("#quality_t", DataTable)
            for turn in range(1, 4):
                await _until(pilot, lambda want=turn: len(asked) == want)
                await pilot.pause(0.1)
                seen.append(str(table.get_row_at(tab.keys.index("agents"))[-1]))
                tab.shown()  # coming straight back asks the board nothing
                await pilot.pause(0.1)
                assert len(asked) == turn
                tab.work_at = float("-inf")  # the answer has grown old
                if turn < len(answers):
                    tab.shown()
        return seen

    assert asyncio.run(go()) == ["\u2026", "\u2013", "#5"]


def test_the_top_command_hands_the_view_the_board_reader(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[DevOrgTop] = []
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)

    def run(view: DevOrgTop) -> None:
        started.append(view)

    monkeypatch.setattr(DevOrgTop, "run", run)
    assert command.top(argparse.Namespace()) == 0
    assert started[0].work_reader is module_work.read
