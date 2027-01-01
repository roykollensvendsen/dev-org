"""The Quality tab's Layers & cycles view is a numbered grid of layer imports (issue #1700, TUI-15)."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import pytest
from rich.text import Text
from textual.widgets import DataTable

from dev_org.entries.tui import screens
from dev_org.entries.tui.quality import layers as quality_layers
from dev_org.entries.tui.quality import sublevels as quality_sublevels
from dev_org.entries.tui.quality.screen import LAYERS, Explain, QualityTab
from dev_org.entries.tui.tests.key_rounds import best_of_rounds
from dev_org.entries.tui.tests.test_tui_quality_modules import DOC as KEPT
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import World

#: TUI-17: switching to the view or moving a row costs at most this much of the view's own time.
LIMIT = 0.1
#: dev-org's own thirteen layers on five levels, with imports down and two up.
NAMES = [
    ("state", 0), ("support", 0), ("core-common", 1), ("policy", 1), ("agents", 2), ("gateway", 2),
    ("machines", 2), ("core", 3), ("service", 4), ("api", 5), ("commands", 5), ("tui", 5), ("voice", 5),
]  # fmt: skip
DOC: dict[str, Any] = {
    **KEPT,
    "layers": [{**KEPT["layers"][0], "layer": name, "rank": rank} for name, rank in NAMES],
    "layer_edges": [
        {"from": "core", "to": "state", "imports": 40},
        {"from": "tui", "to": "core", "imports": 12},
        {"from": "state", "to": "core", "imports": 3},
    ],
    "upward": [{"from": "state", "to": "core.observe.log.log", "imports": 3}],
}


def _plain(row: list[Any]) -> list[str]:
    return [cell.plain for cell in row]


def test_the_grid_numbers_each_layer_by_level_and_colours_its_counts() -> None:
    grid = quality_layers.grid(DOC)
    keys = [key for key, _ in grid.rows]
    assert keys[0] == quality_layers.HEAD
    assert [k for k in keys if k.startswith(quality_layers.RULE)] == [f"rule {n}" for n in range(6)]
    rows = dict(grid.rows)
    # Rows: "level n" on the first layer of a level, then the layer's number and full name.
    assert _plain(rows["state"])[:2] == [" level 0", "  1 state"]
    assert _plain(rows["support"])[:2] == ["", "  2 support"]
    assert _plain(rows["voice"])[1] == " 13 voice"
    # Columns carry the same numbers in one column, with a bar between levels.
    heads = [label for label, _ in grid.columns[2:]]
    assert len(heads) == 1
    assert heads[0].count(quality_layers.BAR) == 5
    assert [p.plain.strip() for p in _layers(grid.columns)] == [str(n) for n in range(1, 14)]
    # Lines cross in ┼; counts down are green, up red; a layer's own cell is a dot.
    assert any("┼" in c for c in _plain(rows["rule 1"]))
    core, state = _layers(rows["core"]), _layers(rows["state"])
    assert core[0].plain.strip() == "40"
    assert _style(core[0]) == "green"
    assert _style(state[7]) == "bold red"
    assert core[7].plain.strip() == "·"
    assert quality_layers.grid({}).rows == []


def _layers(row: list[Any]) -> list[Text]:
    """A grid row's pieces, one per layer column: the counts' cell cut at its bars and widths."""
    cell = row[2]
    text = Text(cell[0]) if isinstance(cell, tuple) else cell
    out: list[Text] = []
    i, bar, width = 0, len(quality_layers.BAR), quality_layers.CELL_W
    while i < len(text.plain):
        if text.plain.startswith(quality_layers.BAR, i):
            i += bar
            continue
        out.append(text[i : i + width])
        i += width
    return out


def _style(piece: Text) -> str:
    return str(piece.spans[0].style) if piece.spans else str(piece.style)


def test_the_notes_name_cycles_imports_up_sdp_breaks_and_the_zone_of_pain() -> None:
    notes = dict(quality_layers.note_rows(DOC))
    assert "module cycles" in notes
    assert "gateway ↔ gh_auth" in " ".join(v for _, v in quality_layers.note_rows(DOC))
    assert notes["up the layers"].startswith(f"{DOC['system']['upward_imports']} imports in 1 pairs")
    assert notes["stable on unstable"].startswith(f"{DOC['system']['sdp_clear']} clear breaks")
    assert notes["zone of pain"].startswith(f"{len(DOC['system']['zone_of_pain'])} modules")


def test_the_layer_pictures_sit_beside_the_demos_with_every_difference_named() -> None:
    shots = Path(__file__).parents[5] / "docs" / "design" / "tui-demo" / "shots" / "quality"
    page = (shots / "layers.md").read_text()
    for name in ("demo-layers.svg", "real-layers.svg", "real-layers-explain.svg"):
        assert name in page
        picture = (shots / name).read_text()
        assert "explain" in name or all(
            f"level&#160;{n}" in picture or f"level {n}" in picture for n in range(6)
        )
    assert "## Every difference" in page


async def _open_layers(pilot: Any, view: Any) -> None:
    await view.push_screen(screens.ProjectScreen("shop"))
    await pilot.pause()
    for _ in range(5):
        await pilot.press("tab")
    await pilot.pause(0.4)


def test_the_layer_grid_numbers_layers_and_skips_rule_rows() -> None:
    async def run() -> None:
        async def reader() -> dict[str, Any]:
            return DOC

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(160, 45)) as pilot:
            await _open_layers(pilot, view)
            tab = view.screen.query_one(QualityTab)
            await pilot.press(*["right"] * QualityTab.BUILT.index(LAYERS))
            await pilot.pause()
            assert tab.view == LAYERS
            assert LAYERS in str(view.screen.query_one("#quality_head").render())
            table = view.screen.query_one("#quality_t", DataTable)
            # The cursor opens on the first layer, never on the header row or a line.
            assert tab.keys[table.cursor_row] == "state"
            seen = ["state"]
            for _ in range(len(tab.keys) + 2):
                await pilot.press("down")
                await pilot.pause()
                seen.append(tab.keys[table.cursor_row])
            assert all(quality_layers.resting(key) for key in seen)
            assert dict.fromkeys(seen) == dict.fromkeys(name for name, _ in NAMES)
            for _ in range(len(tab.keys) + 2):
                await pilot.press("up")
                await pilot.pause()
                assert quality_layers.resting(tab.keys[table.cursor_row])
            assert tab.keys[table.cursor_row] == "state"
            # '?' opens the notes on cycles, imports up, SDP and the zone of pain.
            await pilot.press("question_mark")
            await pilot.pause()
            assert isinstance(view.screen, Explain)
            assert view.screen.view == LAYERS
            await pilot.press("escape")
            await pilot.pause()
            # Right moves on through every later view, then wraps back to Summary, with its usual
            # padding. The count comes from the views built, so a new view never breaks this test.
            await pilot.press(*["right"] * (len(QualityTab.BUILT) - QualityTab.BUILT.index(LAYERS)))
            await pilot.pause()
            assert tab.view == "Summary"
            assert table.cell_padding == 1

    asyncio.run(run())


@pytest.mark.speed
def test_switching_to_the_layer_grid_and_moving_its_rows_stays_inside_a_tenth_of_a_second() -> None:
    to_grid = ["right"] * QualityTab.BUILT.index(LAYERS)
    keys = [*to_grid, "down", "down", "end", "home", "up", "down", "left", "right"]

    async def run() -> list[float]:
        took: list[float] = []

        async def reader() -> dict[str, Any]:
            return DOC

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(160, 45)) as pilot:
            view.speed = 0
            await _open_layers(pilot, view)
            for key in keys:
                cpu = time.process_time()
                await pilot.press(key)
                await pilot.pause()
                took.append(time.process_time() - cpu)
            assert view.screen.query_one(QualityTab).view == LAYERS
        return took

    best = best_of_rounds(run, LIMIT)
    slow = {f"{i}:{keys[i]}": round(t, 3) for i, t in enumerate(best) if t >= LIMIT}
    assert not slow, f"keys over {LIMIT} s: {slow}"


#: Core's bottom sub-level, most used first: each module and how many in core import it.
BOTTOM = {"log": 3, "left": 1, "right": 1, "a": 0, "b": 0, "c": 0, "d": 0}
#: A kept document's sub-levels (issue #3097): core in three sub-levels with a cycle, service in one.
SUBLEVELS: dict[str, Any] = {
    **KEPT,
    "sublevels": [
        {
            "layer": "core",
            "modules": 9,
            "edges": 8,
            "cycles": [["core.left", "core.right"]],
            "levels": [
                {
                    "level": 0,
                    "modules": [f"core.{m}" for m in BOTTOM],
                    "users": {f"core.{m}": n for m, n in BOTTOM.items()},
                },
                {"level": 1, "modules": ["core.merge"], "users": {"core.merge": 1}},
                {"level": 2, "modules": ["core.board_loop"], "users": {"core.board_loop": 0}},
            ],
        },
        {
            "layer": "service",
            "modules": 1,
            "edges": 0,
            "cycles": [],
            "levels": [{"level": 0, "modules": ["hub"], "users": {"hub": 0}}],
        },
    ],
}


def test_the_sublevels_rows_name_each_level_and_its_most_used_modules() -> None:
    rows = dict(quality_sublevels.rows(SUBLEVELS))
    assert list(rows) == ["core", "core/0", "core/1", "core/2", "service", "service/0"]
    assert _plain(rows["core"]) == ["core", "9", "3 levels, 8 imports inside, 1 cycles"]
    assert str(rows["core"][2].style) == "dim"
    # Six modules by name without the layer's prefix, then how many more.
    assert _plain(rows["core/0"]) == [
        "  core 0",
        "7",
        "log (3), left (1), right (1), a (0), b (0), c (0)  +1",
    ]
    assert _plain(rows["service/0"]) == ["  service 0", "1", "hub (0)"]
    assert quality_sublevels.title(SUBLEVELS) == quality_sublevels.TITLE
    assert "widest is level 0 with 7" in quality_sublevels.note(SUBLEVELS).plain


def test_without_kept_sublevels_the_view_says_how_to_measure_them() -> None:
    assert quality_sublevels.rows(KEPT) == []
    assert quality_sublevels.title(KEPT) == quality_sublevels.EMPTY
    assert quality_sublevels.note(KEPT).plain == ""


def test_the_sublevels_view_shows_every_sub_level_of_the_kept_document_in_the_tab() -> None:
    async def run() -> None:
        async def reader() -> dict[str, Any]:
            return SUBLEVELS

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(160, 45)) as pilot:
            await _open_layers(pilot, view)
            tab = view.screen.query_one(QualityTab)
            await pilot.press(*["right"] * QualityTab.BUILT.index(quality_sublevels.VIEW))
            await pilot.pause()
            assert tab.view == quality_sublevels.VIEW
            assert quality_sublevels.TITLE in str(view.screen.query_one("#quality_head").render())
            table = view.screen.query_one("#quality_t", DataTable)
            assert tab.keys == ["core", "core/0", "core/1", "core/2", "service", "service/0"]
            assert [str(c) for c in table.get_row("core/1")] == ["  core 1", "1", "merge (1)"]
            await pilot.press("question_mark")
            await pilot.pause()
            assert isinstance(view.screen, Explain)
            assert view.screen.view == quality_sublevels.VIEW
            await pilot.press("escape")

    asyncio.run(run())


_DESIGN = Path(__file__).resolve().parents[5] / "docs" / "design" / "tui-demo"
#: The sub-levels the approved draft drew, measured on main's own code (22 Dec 2026): 24 rows.
DRAFT_DOC = _DESIGN / "quality-draft.json"
#: The sub-levels `dev-org quality --json` measured on main on 25 Dec 2026: 30 rows.
MAIN_DOC = _DESIGN / "shots" / "quality" / "sublevels-main.json"


@pytest.mark.speed
@pytest.mark.parametrize("kept", [DRAFT_DOC, MAIN_DOC], ids=["draft", "main"])
def test_the_sublevels_view_answers_each_key_within_100_ms(kept: Path) -> None:
    """Issue #3304, TUI-17: opening the view, moving its rows, '?' and leaving, each in 0.1 s."""
    drawn = json.loads(kept.read_text())
    doc = {"sublevels": drawn["sublevels"], "system": drawn["system"]}
    to_view = ["right"] * QualityTab.BUILT.index(quality_sublevels.VIEW)
    keys = [*to_view, "down", "down", "end", "home", "up", "question_mark", "escape", "left", "right"]

    async def run() -> list[float]:
        took: list[float] = []

        async def reader() -> dict[str, Any]:
            return doc

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(160, 45)) as pilot:
            view.speed = 0
            await _open_layers(pilot, view)
            for key in keys:
                cpu = time.process_time()
                await pilot.press(key)
                await pilot.pause()
                took.append(time.process_time() - cpu)
            assert view.screen.query_one(QualityTab).view == quality_sublevels.VIEW
        return took

    best = best_of_rounds(run, LIMIT)
    slow = {f"{i}:{keys[i]}": round(t, 3) for i, t in enumerate(best) if t >= LIMIT}
    assert not slow, f"keys over {LIMIT} s: {slow}"
