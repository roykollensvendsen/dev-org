"""The line that says what is held back and why keeps its words and colours (issue #2572).

The expected lines were recorded from the one long function that built the
line before it was split into steps, so a step that drops a word, a colour
or a line break is caught here.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.entries.tui import widgets
from dev_org.entries.tui.tests.complexity_door import complexity
from dev_org.entries.tui.widgets import held_line
from dev_org.entries.tui.world import HELD, RED, YEL, Hub, Issue, World

NARROW, WIDE = 80, 200
#: The reasons as the view knows them; the first two wait for the owner, the third frees itself.
SPLIT, NO_WHY, OVERLAP = (reason for reason, _, _ in HELD[:3])

Piece = tuple[str, str]
START: Piece = (" Not picked  ", "bold")
DOT: Piece = (" · ", "grey35")
END: Piece = ("\n  yellow waits for you · Flow in a project lists them", "grey50")


def _world(*whys: str) -> World:
    """A world with two quiet hubs and one held item in ``shop`` for each reason given."""
    world = World()
    world.hubs = [Hub(name, "cloud", "srv-1", "1.0", 2, 0.0, 1.0, "full") for name in ("shop", "docs")]
    world.issues = [Issue("shop", n, "a title", "waiting", why=why) for n, why in enumerate(whys)]
    world.idle = {}
    return world


def _pieces(world: World, project: str | None, w: int) -> list[Piece]:
    """The line as the pieces it was put together from: each text with its style."""
    line = held_line(world, project, w)
    return [(line.plain[span.start : span.end], str(span.style)) for span in line.spans]


def _steps(start: str) -> dict[str, int]:
    """The complexity of ``start`` and of each function of its module it reaches."""
    tree = ast.parse(pathlib.Path(widgets.__file__).read_text(encoding="utf-8"))
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    found: dict[str, int] = {}
    left = [start]
    while left:
        name = left.pop()
        if name in functions and name not in found:
            found[name] = complexity(functions[name])
            left += [node.id for node in ast.walk(functions[name]) if isinstance(node, ast.Name)]
    return found


def test_no_step_of_the_held_line_is_over_ten() -> None:
    """The line and each step it is built from count at most 10, as the quality ratchet counts."""
    steps = _steps("held_line")
    assert len(steps) > 1, "the line is built in steps"
    assert not {name: n for name, n in steps.items() if n > 10}, steps


def test_the_held_line_reads_the_same_as_before() -> None:
    """None, one and several held, at a narrow and a wide width."""
    mine, other = f"bold {YEL}", "grey85"
    nothing = [START, ("nothing held back", "grey62"), END]
    assert _pieces(_world(), None, NARROW) == nothing
    assert _pieces(_world(), None, WIDE) == nothing

    one = _world(SPLIT)
    assert _pieces(one, None, NARROW) == [START, ("1 split", mine), END]
    assert _pieces(one, None, WIDE) == [START, ("1 must be split first", mine), END]

    several = _world(OVERLAP, SPLIT, NO_WHY, SPLIT)
    assert _pieces(several, None, NARROW) == [
        *(START, ("2 split", mine), DOT, ("1 no why", mine), DOT, ("1 overlap", other), END)
    ]
    assert _pieces(several, None, WIDE) == [
        *(START, ("2 must be split first", mine), DOT, ("1 does not say why", mine), DOT),
        *(("1 overlaps a delivery in flight", other), END),
    ]
    assert _pieces(several, "docs", WIDE) == nothing


def test_a_paused_hub_opens_the_held_line() -> None:
    """The pause stands on its own row, with what frees it only where there is room."""
    world = _world()
    world.hubs[0].pause, world.hubs[0].pause_frees = "3 failed in a row", "a merge frees it"
    paused = [(" ⏸ PAUSED ", f"bold {RED} reverse"), (" shop: 3 failed in a row", f"bold {RED}")]
    rest = _pieces(_world(), None, WIDE)
    assert _pieces(world, None, NARROW) == [*paused, ("  · Flow says what frees it\n", "grey70"), *rest]
    assert _pieces(world, "shop", WIDE) == [*paused, ("  ·  a merge frees it\n", "grey70"), *rest]
    assert _pieces(world, "docs", WIDE) == rest


def test_free_lanes_close_the_held_line_longest_first() -> None:
    """One lane on a narrow screen, three on a wide one, red from half an hour."""
    world = _world()
    world.idle = {"shop": 7, "docs": 30, "gen2": 4, "dev-org": 12, "site": 5}
    start, nothing, end = _pieces(_world(), None, WIDE)
    label = ("     lane free  ", "grey62")
    docs, dev_org, shop = ("docs 30m  ", f"bold {RED}"), ("dev-org 12m  ", "grey85"), ("shop 7m  ", "grey85")
    assert _pieces(world, None, NARROW) == [start, nothing, label, docs, end]
    assert _pieces(world, None, WIDE) == [start, nothing, label, docs, dev_org, shop, end]
    assert _pieces(world, "shop", WIDE) == [start, nothing, label, shop, end]
    assert _pieces(world, "gen2", WIDE) == [start, nothing, end]
