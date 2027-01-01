"""The Machines screen says the same for each state a machine can have, and for none (issue #2784).

The expected text also holds on the single long function that drew the screen
before commit 1876393d split it, so a step that drops a word or a row is caught
here. Colours are pinned beside this file, in ``test_section_screens_steps.py``.
"""

from __future__ import annotations

import ast
import asyncio
import inspect
import textwrap
from typing import Any

from textual.widgets import DataTable, Static

from dev_org.entries.tui import sections
from dev_org.entries.tui.sections import MachinesScreen
from dev_org.entries.tui.tests.complexity_door import complexity
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import Hub, Machine, Session, World

#: Every function the split took out of ``MachinesScreen.update_body``, and what the head line counts with.
STEPS = ("lanes_in_use", "trouble_first", "lane_marks", "work_on", "free_room", "machine_cells")


def _world() -> World:
    """A world that stands still: one machine in each state, and a place without any."""
    world = World()
    world.real = True  # never simulated forward while a test looks at it
    world.places = {"cloud": {"allow": "sessions", "note": "", "cap": 0.0, "spent": 0.0}}
    world.machines = [
        Machine("cloud", "idle", 2),
        Machine("cloud", "partly", 3, busy=1),
        Machine("cloud", "full", 4, busy=4),
        Machine("cloud", "low-tmp", 1, tmp_free=1.5),
        Machine("cloud", "low-mem", 1, mem_free=0.5),
        Machine("cloud", "low-disk", 1, disk_free=9),
        Machine("cloud", "dead", 2, state="down"),
        Machine("cloud", "dead-busy", 2, state="down", busy=1),
    ]
    world.hubs = [Hub("shop", "cloud", "full", "1.0", 2, 0.0, 1.0, "full")]
    world.sessions = [Session("shop", 400 + n, "cloud", "full", "abcd"[n], "claude") for n in range(4)]
    world.sessions.append(Session("docs", 29, "cloud", "partly", "a", "claude"))
    world.sessions.append(Session("docs", 30, "cloud", "dead-busy", "b", "claude"))
    return world


def _text(screen: Any) -> list[str]:
    """The head line, the table's title and headings, then each row, with the cells apart by ``|``."""
    table = screen.query_one("#mt", DataTable)
    return [
        screen.query_one("#mhead", Static).content.plain,
        str(table.border_title),
        "|".join(str(column.label) for column in table.columns.values()),
        *("|".join(cell.plain for cell in table.get_row(key)) for key in table.rows),
    ]


def _shown(*places: str) -> list[list[str]]:
    """What the Machines screen of each place says in a wide window."""
    view: Any = DevOrgTop(_world())

    async def run() -> list[list[str]]:
        found = []
        async with view.run_test(size=(160, 40)) as pilot:
            for place in places:
                screen = MachinesScreen(place)
                view.push_screen(screen)
                await pilot.pause()
                found.append(_text(screen))
        return found

    return asyncio.run(run())


LEGEND = "   one mark per lane: ● running  ○ free"
HEADINGS = "machine|lanes|busy|state|free|working on"
ROOM = "|/tmp 12G disk 80G mem 9G |"
EVERY_STATE = [
    " cloud  8 machines · 6 of 16 lanes busy · you allow sessions" + LEGEND,
    "cloud · 8 machines",
    HEADINGS,
    f"dead-busy|✗ ✗ |1/2|✗ down{ROOM}docs#30›b  ",
    f"dead|✗ ✗ |0/2|✗ down{ROOM}",
    "low-mem|○ |0/1|● up|/tmp 12G disk 80G mem 0.5G |",
    "low-tmp|○ |0/1|● up|/tmp 1.5G disk 80G mem 9G |",
    f"full|● ● ● ● |4/4|● up{ROOM}hub shop  shop#400›a  shop#401›b  shop#402›c  +1",
    f"partly|● ○ ○ |1/3|● up{ROOM}docs#29›a  ",
    f"idle|○ ○ |0/2|● up{ROOM}",
    "low-disk|○ |0/1|● up|/tmp 12G disk 9G mem 9G |",
]
NO_MACHINES = [
    " empty  0 machines · 0 of 0 lanes busy · you allow \N{EN DASH}" + LEGEND,
    "empty · 0 machines",
    HEADINGS,
]


def test_every_machine_state_and_an_empty_list_keep_their_text() -> None:
    """Idle, partly busy, full, short of room, down, and no machines at all read as recorded."""
    every_state, no_machines = _shown("cloud", "empty")
    assert every_state == EVERY_STATE
    assert no_machines == NO_MACHINES


def _score(function: Any) -> int:
    """A function's complexity, as the quality ratchet counts it."""
    return complexity(ast.parse(textwrap.dedent(inspect.getsource(function))).body[0])


def test_every_step_of_the_machines_screen_stays_within_complexity_ten() -> None:
    """The function that draws the screen and each step split out of it count at most 10."""
    scores = {name: _score(getattr(sections, name)) for name in STEPS}
    scores["update_body"] = _score(MachinesScreen.update_body)
    over = {name: score for name, score in scores.items() if score > 10}
    assert not over, f"functions over complexity 10: {over}"
