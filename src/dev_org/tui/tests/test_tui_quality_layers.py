"""The Quality tab's Layers & cycles view is a numbered grid of layer imports (issue #1700, TUI-15)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import pytest
from rich.text import Text
from textual.widgets import DataTable

from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.quality import sublevels as quality_sublevels
from dev_org.tui import screens
from dev_org.tui.quality import layers as quality_layers
from dev_org.tui.quality.screen import LAYERS, Explain, QualityTab
from dev_org.tui.tests.key_rounds import best_of_rounds
from dev_org.tui.tests.test_tui_quality_modules import DOC as KEPT
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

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
    "upward": [{"from": "state", "to": "core.log", "imports": 3}],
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
    shots = Path(__file__).parents[4] / "docs" / "design" / "tui-demo" / "shots" / "quality"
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
            await pilot.press("right", "right", "right", "right")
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
    keys = ["right", "right", "right", "right", "down", "down", "end", "home", "up", "down", "left", "right"]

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


def _sublevel_checkout(tmp_path: Path) -> Path:
    """A checkout whose core has two modules at the bottom, one above them, and a command over it."""
    files = {
        "core/left.py": "",
        "core/right.py": "",
        "core/merge.py": "from dev_org.core import left, right\n",
        "commands/run.py": "from dev_org.core import merge\n",
    }
    for name, text in files.items():
        path = tmp_path / "src" / "dev_org" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return tmp_path


def test_the_sub_levels_view_lists_every_level_of_each_layer_with_its_modules(tmp_path: Path) -> None:
    doc = {"sublevels": quality_layers.read_sublevels(_sublevel_checkout(tmp_path))}
    rows = {key: _plain(cells) for key, cells in quality_layers.sublevel_rows(doc)}
    assert list(rows) == ["core", "core/0", "core/1", "commands", "commands/0"]
    assert rows["core"] == ["core", "3", "2 levels, 2 imports inside, 0 cycles"]
    assert rows["core/0"] == ["  core 0", "2", "left (1), right (1)"]
    assert rows["core/1"] == ["  core 1", "1", "merge (0)"]
    assert rows["commands/0"][:2] == ["  commands 0", "1"]


def test_the_sub_levels_view_reads_the_core_measure_and_counts_no_level_itself(tmp_path: Path) -> None:
    checkout = _sublevel_checkout(tmp_path)
    found = quality_sublevels.inner_orders(
        checkout / "src" / "dev_org", quality_layers.SUBLEVEL_LAYERS, adapter=PythonAdapter()
    )
    assert quality_layers.read_sublevels(checkout) == found
    # A level the measure gives is drawn as given, even one the imports would not give.
    made_up = [{**found[0], "sublevels": [["core.merge"], ["core.left", "core.right"]]}]
    rows = dict(quality_layers.sublevel_rows({"sublevels": made_up}))
    assert _plain(rows["core/0"])[2] == "merge (0)"
    assert quality_layers.read_sublevels(tmp_path / "elsewhere") == []


def test_the_sub_levels_view_follows_layers_in_the_tab_and_explains_itself() -> None:
    doc = {
        **DOC,
        "sublevels": [{"layer": "core", "sublevels": [["core.a"]], "users": {}, "edges": 0, "cycles": []}],
    }

    async def reader() -> dict[str, Any]:
        return doc

    async def run() -> None:
        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(160, 45)) as pilot:
            view.speed = 0
            await _open_layers(pilot, view)
            await pilot.press(*["right"] * QualityTab.BUILT.index(LAYERS))
            await pilot.pause()
            tab = view.screen.query_one(QualityTab)
            assert tab.view == LAYERS
            await pilot.press("right")  # the draft's order: Sub-levels right after Layers & cycles
            await pilot.pause()
            assert tab.view == quality_layers.SUBLEVELS
            assert tab.keys == ["core", "core/0"]
            assert "1 levels by their imports" in str(tab.why)
            await pilot.press("question_mark")
            await pilot.pause()
            assert isinstance(view.screen, Explain)
            assert view.screen.view == quality_layers.SUBLEVELS

    asyncio.run(run())
