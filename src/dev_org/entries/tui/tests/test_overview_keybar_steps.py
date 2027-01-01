"""The overview of hubs and places, and the key bar, keep their words and colours (issue #2748).

The expected lines were recorded from the two long functions that built them
before they were split into steps, so a step that drops a word, a colour or
the cursor is caught here.
"""

from __future__ import annotations

import ast
import asyncio
import functools
import pathlib
from typing import TYPE_CHECKING

from dev_org.entries.tui import app, keybar
from dev_org.entries.tui.keybar import DOES, KEY, KeyBar
from dev_org.entries.tui.tests.complexity_door import complexity
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import World

if TYPE_CHECKING:
    from types import ModuleType

    from textual.pilot import Pilot

WIDTHS = WIDE, NARROW, TINY = 200, 60, 20
READ_AT = "2026-12-15T14:32:00+00:00"
STATUS: dict[str, object] = {
    "read_at": READ_AT,
    "body": {"project": "shop", "blocks": {"running": {"at_once": 4, "items": []}, "next": {"ready": 2}}},
}
PLACES: dict[str, object] = {
    "read_at": READ_AT,
    "body": {
        "places": [
            {"name": "unknown", "lanes": {"busy": 1, "at_once": 4}, "spend": {"cap_usd": None}},
            {"name": "capped", "lanes": {"busy": 2}, "spend": {"spent_usd": 9.126, "cap_usd": 20.0}},
            {"name": "both", "lanes": {}, "spend": {"spent_usd": None, "cap_usd": 5}},
            {"name": "uncapped", "spend": {"spent_usd": 0}},
        ]
    },
}


def _overview(target: int, row: int, *, colour: bool = False) -> list[str]:
    """The overview's own lines with the cursor on one row of one of its two tables."""
    top = app.Top(status=STATUS, places=PLACES, target=target, rows=(row, 0))
    return app.SCREENS["overview"](top, app.Pen(width=60, colour=colour))


async def _bar_at(pilot: Pilot[None], view: DevOrgTop, width: int) -> KeyBar:
    """The key bar once it has taken the new width; a loaded machine may need more than one pause."""
    for _ in range(200):
        await pilot.pause(0.05)
        bar = view.screen.query_one(KeyBar)
        if bar.size.width == width:
            return bar
    assert bar.size.width == width
    return bar


@functools.cache
def _bars() -> dict[int, list[tuple[str, str]]]:
    """The key bar at each width as its pieces, text and style, from one run of the view: a start is slow."""

    async def go() -> dict[int, list[tuple[str, str]]]:
        view = DevOrgTop(World())
        bars: dict[int, list[tuple[str, str]]] = {}
        async with view.run_test(size=(WIDTHS[0], 24)) as pilot:
            for width in WIDTHS:
                await pilot.resize_terminal(width, 24)
                bar = await _bar_at(pilot, view, width)
                line = bar.line()
                bars[width] = [(line.plain[span.start : span.end], str(span.style)) for span in line.spans]
        return bars

    return asyncio.run(go())


def _pieces(*entries: tuple[str, str]) -> list[tuple[str, str]]:
    """The pieces of these entries: the keys in their colour, then what they do in its own."""
    return [piece for keys, does in entries for piece in ((f" {keys}", KEY), (f" {does} ", DOES))]


def _steps(module: ModuleType, start: str) -> dict[str, int]:
    """The complexity of ``start`` and of each function or method of its module it reaches."""
    tree = ast.parse(pathlib.Path(str(module.__file__)).read_text(encoding="utf-8"))
    functions = {node.name: node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    found: dict[str, int] = {}
    left = [start]
    while left:
        name = left.pop()
        if name in functions and name not in found:
            found[name] = complexity(functions[name])
            inside = list(ast.walk(functions[name]))
            left += [node.id for node in inside if isinstance(node, ast.Name)]
            left += [node.attr for node in inside if isinstance(node, ast.Attribute)]
    return found


def test_no_step_of_the_overview_or_the_key_bar_is_over_ten() -> None:
    """Both functions and each step they are built from count at most 10, as the quality ratchet counts."""
    overview, bar = _steps(app, "_overview"), _steps(keybar, "line")
    assert {"_hub_row", "_place_row", "_money"} <= set(overview)
    assert {"_entries", "_shown", "_that_fit"} <= set(bar)
    assert not {name: n for name, n in [*overview.items(), *bar.items()] if n > 10}


def test_the_overview_shows_unknown_spend_and_the_spending_cap() -> None:
    """Spend is unknown or an amount, with its cap only where one is set."""
    assert _overview(target=1, row=9) == [
        "─ Project hubs ─────────────────────────────────────────────",
        "project hub       lanes       flow today              you",
        "● shop            0/4         ○2 ●0 ✗0 ✓0             —",
        "  no stalls reported",
        "",
        "─ Places ───────────────────────────────────────────────────",
        "place             lanes busy        spent of cap",
        "unknown           1/4               unknown",
        "capped            2                 $9.13 of $20",
        "both              0                 unknown of $5",
        "uncapped          0                 $0.00",
    ]


def test_the_overview_lights_only_the_row_the_cursor_is_on() -> None:
    """The cursor stands on the hub, on its stalls, or on one place, never on two rows."""
    plain = _overview(target=1, row=9)
    for target, row, at in ((0, 0, 2), (0, 1, 3), (1, 0, 7), (1, 3, 10)):
        drawn = _overview(target, row)
        assert drawn[at] == ">" + plain[at]
        assert [*drawn[:at], *drawn[at + 1 :]] == [*plain[:at], *plain[at + 1 :]]
    assert _overview(1, 1, colour=True)[8] == f"\033[7m{plain[8]}\033[0m"


def test_a_wide_key_bar_names_every_key_with_help_and_quit_last() -> None:
    """Every key shows, a group's keys stand together, and help and quit close the line."""
    assert _bars()[WIDE] == _pieces(
        ("↑↓", "row"),
        ("Home/End", "first/last"),
        ("PgUp/PgDn", "screen"),
        ("⏎", "open"),
        ("tab shift+tab", "tables"),
        ("esc", "back"),
        ("M", "move"),
        ("1 2 3 4 5 6", "sections"),
        ("p P", "project filter"),
        ("l L", "place filter"),
        ("0", "clear filters"),
        ("?", "help"),
        ("q", "quit"),
    )


def test_a_narrow_key_bar_keeps_help_and_quit() -> None:
    """Keys that do not fit give way, a shorter later one may still show, help and quit stay."""
    help_and_quit = (("?", "help"), ("q", "quit"))
    assert _bars()[NARROW] == _pieces(
        ("↑↓", "row"), ("Home/End", "first/last"), ("⏎", "open"), *help_and_quit
    )
    assert _bars()[TINY] == _pieces(*help_and_quit)
