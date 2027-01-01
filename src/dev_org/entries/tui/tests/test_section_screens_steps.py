"""The machines, places and follow screens keep their words, colours and rows (issue #2692).

The expected screens were recorded from the long functions that filled them
before those were split into steps, so a step that drops a word, a colour or
a row is caught here. Each text is written with ``[style]`` wherever its style changes.
"""

from __future__ import annotations

import ast
import asyncio
import pathlib
from typing import Any

from rich.text import Text
from textual.widgets import DataTable, Static

from dev_org.entries.tui import sections
from dev_org.entries.tui.sections import FollowScreen, MachinesScreen, PlacesScreen
from dev_org.entries.tui.tests.complexity_door import complexity
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import BLUE, GREEN, RED, Hub, Machine, Session, World, ref

NARROW, WIDE = 80, 160
COLOURS = {BLUE: "blue", GREEN: "green", RED: "red"}


def _world() -> World:
    """A world that stands still, with a full, a short, a free and a dead machine."""
    world = World()
    world.real = True  # never simulated forward while a test looks at it
    world.places = {
        "cloud": {"allow": "hubs, sessions", "note": "TDX attested", "cap": 6.0, "spent": 4.5},
        "laptop": {"allow": "sessions", "note": "", "cap": 0.0, "spent": 0.0},
    }
    world.machines = [
        Machine("cloud", "idle-1", 2),
        Machine("cloud", "full-1", 5, busy=4),
        Machine("cloud", "short-1", 2, busy=1, tmp_free=0.6, disk_free=9, mem_free=1.5),
        Machine("cloud", "dead-1", 3, state="down"),
        Machine("laptop", "home-1", 2, state="down"),
    ]
    world.hubs = [Hub("shop", "cloud", "full-1", "1.0", 2, 0.0, 1.0, "full")]
    world.sessions = [Session("shop", 400 + n, "cloud", "full-1", "abcd"[n], "claude") for n in range(4)]
    world.sessions.append(Session("docs", 29, "cloud", "short-1", "a", "claude"))
    where = Text("cloud›full-1")
    world.events = [
        ("14:01", "done", ref("shop", 400), where, "merged first"),
        ("14:02", "done", ref("shop", 400), where, "merged again"),
        (
            "14:03",
            "failed",
            ref("a-long-project", 7),
            Text("a-place-with-a-long-name›and-machine"),
            "stopped",
        ),
        ("14:04", "running", ref("docs", 29), where, "started"),
    ]
    return world


def _styles(text: Text, at: int) -> str:
    """The styles on one character, outermost first, with the view's colours by name."""
    styles = [str(text.style), *(str(span.style) for span in text.spans if span.start <= at < span.end)]
    named = " ".join(filter(None, styles))
    for colour, name in COLOURS.items():
        named = named.replace(colour, name)
    return named


def _marked(cell: object) -> str:
    """A cell's text, with ``[style]`` wherever the style changes."""
    if not isinstance(cell, Text):
        return str(cell)
    marked, last = "", ""
    for at, letter in enumerate(cell.plain):
        style = _styles(cell, at)
        marked += (f"[{style}]" if style != last else "") + letter
        last = style
    return marked


def _static(screen: Any, name: str) -> list[str]:
    return _marked(screen.query_one(name, Static).content).split("\n")


def _table(screen: Any, name: str) -> list[str]:
    """The table's headings, then each row's key and cells."""
    table = screen.query_one(name, DataTable)
    heads = " | ".join(f"{column.label}:{column.width}" for column in table.columns.values())
    rows = [
        " | ".join([str(key.value), *(_marked(cell) for cell in table.get_row(key))]) for key in table.rows
    ]
    return [heads, *rows]


def _shown(width: int) -> dict[str, list[str]]:
    """What each of the three screens shows in a window this wide."""
    view: Any = DevOrgTop(_world())

    async def run() -> dict[str, list[str]]:
        found: dict[str, list[str]] = {}
        async with view.run_test(size=(width, 40)) as pilot:
            places, machines, follow = PlacesScreen("laptop"), MachinesScreen("cloud"), FollowScreen()
            view.push_screen(places)
            await pilot.pause()
            found["places"] = [*_table(places, "#pl"), *_static(places, "#grid")]
            assert places.selected() == "laptop"
            await pilot.press("up")
            await pilot.pause()
            found["the other place"] = _static(places, "#grid")
            view.push_screen(machines)
            await pilot.pause()
            found["machines"] = [*_static(machines, "#mhead"), *_table(machines, "#mt")]
            view.push_screen(follow)
            await pilot.pause()
            found["follow"] = [follow.command, *_static(follow, "#flog")]
            view.project_filter = "a-long"
            await pilot.press("e")
            follow.refresh_all()
            found["follow, errors of one project"] = [follow.command, *_static(follow, "#flog")]
        return found

    return asyncio.run(run())


LEGEND = " [bold bold blue]● running[bold]   [bold grey62]○ ready[bold]   [bold bold red]✗ down[bold]   "
PLACES = [
    (
        "cloud | [bold]cloud | [grey70]hubs, sessions · TDX attested | 4 | [blue]███[blue grey27]░░░░░"
        "[blue grey85] 5/12 | [bold green]● up | [grey85]$4.50 of $6"
    ),
    (
        "laptop | [bold]laptop | [grey70]sessions | 1 | [blue grey27]░░░░░░░░"
        "[blue grey85] 0/2 | [bold red]✗ down | [grey85]—"
    ),
    "[bold] laptop: one mark per machine",
    " [bold bold red]✗ [bold]",
    LEGEND,
]
OTHER_PLACE = [
    "[bold] cloud: one mark per machine",
    " [bold grey62]○ [bold bold blue]● ● [bold bold red]✗ [bold]",
    LEGEND,
]
MACHINES_HEAD = (
    "[bold] cloud[grey70]  4 machines · 5 of 12 lanes busy · you allow hubs, sessions"
    "[grey50]   one mark per lane: [bold blue]● running[]  [grey62]○ free"
)
#: Each machine's row up to its free room, the room, and what it works on; the dead one comes first.
MACHINES = [
    (
        "dead-1 | [bold]dead-1 | [bold red]✗ ✗ ✗  | [grey85]0/3 | [bold red]✗ down | ",
        "[grey70]/tmp 12G disk 80G mem 9G  | ",
        "",
    ),
    (
        "short-1 | [bold]short-1 | [bold blue]● [grey62]○  | [grey85]1/2 | [bold green]● up | ",
        "[bold red]/tmp 0.6G disk 9G mem 1.5G  | ",
        "[grey70]docs[bold]#29[grey50]›a  ",
    ),
    (
        "full-1 | [bold]full-1 | [bold blue]● ● ● ● [grey62]○  | [grey85]4/5 | [bold green]● up | ",
        "[grey70]/tmp 12G disk 80G mem 9G  | ",
        (
            "[bold green]hub shop  [grey70]shop[bold]#400[grey50]›a  [grey70]shop[bold]#401[grey50]›b  "
            "[grey70]shop[bold]#402[grey50]›c  +1"
        ),
    ),
    (
        "idle-1 | [bold]idle-1 | [grey62]○ ○  | [grey85]0/2 | [bold green]● up | ",
        "[grey70]/tmp 12G disk 80G mem 9G  | ",
        "",
    ),
]
ERRORS_COMMAND = "dev-org follow --project a-long --errors"
MERGED = "14:02 [bold green]✓[] [grey70]shop[bold]#400[]      "
STOPPED = "14:03 [bold red]✗[] [grey70]a-long-project[bold]#7[] "
STARTED = "14:04 [bold blue]●[] [grey70]docs[bold]#29[]       "
FULL_1 = "cloud›full-1              "
LONG_PLACE = "a-place-with-a-long-name›and-machine "

EXPECTED: dict[int, dict[str, list[str]]] = {
    NARROW: {
        "places": [
            "place:11 | you allow:11 | machines:9 | lanes:11 | state:10 | spent:12",
            *PLACES,
        ],
        "the other place": OTHER_PLACE,
        "machines": [
            MACHINES_HEAD,
            "machine:10 | lanes:14 | busy:6 | state:8 | working on:24",
            *(start + work for start, _, work in MACHINES),
        ],
        "follow": [
            "dev-org follow",
            "[grey50]",
            MERGED + "[grey85]merged again[grey50]   \N{MULTIPLICATION SIGN}2",
            STOPPED + "[grey85]stopped[grey50]",
            STARTED + "[grey85]started",
        ],
        "follow, errors of one project": [ERRORS_COMMAND, "[grey50]", STOPPED + "[grey85]stopped"],
    },
    WIDE: {
        "places": [
            "place:12 | you allow:28 | machines:9 | lanes:16 | state:10 | spent:14",
            *PLACES,
        ],
        "the other place": OTHER_PLACE,
        "machines": [
            MACHINES_HEAD,
            "machine:10 | lanes:14 | busy:6 | state:8 | free:31 | working on:44",
            *(start + room + work for start, room, work in MACHINES),
        ],
        "follow": [
            "dev-org follow",
            "[grey50]",
            MERGED + FULL_1 + "[grey85]merged again[grey50]   \N{MULTIPLICATION SIGN}2",
            STOPPED + LONG_PLACE + "[grey85]stopped[grey50]",
            STARTED + FULL_1 + "[grey85]started",
        ],
        "follow, errors of one project": [
            ERRORS_COMMAND,
            "[grey50]",
            STOPPED + LONG_PLACE + "[grey85]stopped",
        ],
    },
}


def test_the_three_screens_keep_their_text_at_both_widths() -> None:
    """Every heading, row, word and colour is as recorded, at a narrow and a wide window."""
    assert _shown(NARROW) == EXPECTED[NARROW]
    assert _shown(WIDE) == EXPECTED[WIDE]


def test_the_section_steps_stay_within_complexity_ten() -> None:
    """Every function behind the section screens counts at most 10, as the quality ratchet counts."""
    tree = ast.parse(pathlib.Path(sections.__file__).read_text(encoding="utf-8"))
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]
    assert {"update_body", "draw_grid"} <= {node.name for node in functions}
    over = {f"{node.name}:{node.lineno}": score for node in functions if (score := complexity(node)) > 10}
    assert not over, f"functions over complexity 10: {over}"
