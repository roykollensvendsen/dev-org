"""Every key pressed on the real view, from every screen the owner starts on (issue #1366).

On 17 December the owner's first use of ``dev-org top`` crashed three times on
Enter, each time because a screen read a field only the demo's world carries.
The tests that pressed keys all used the demo world. This walk runs the view
the way ``dev-org top`` runs it, over worlds built from recorded traces, and
fails on any exception with the keys that led to it.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
from textual.widget import Widget
from textual.widgets import DataTable

from dev_org.entries.tui.tests import real_trace_fixture
from dev_org.entries.tui.top import DevOrgTop

if TYPE_CHECKING:
    import pathlib

    from textual.pilot import Pilot

#: Rows pressed per table, at most.
ROWS = 20
#: Rows of one kind pressed per table, at most: the first, a second, and a third that differs in data.
SAME_KIND = 3
#: The project screen's tabs: Now, Board, Flow, History, Where, Settings.
TABS = 6
#: Section keys: each one first goes back to the org screen, so it acts the same from anywhere.
SECTIONS = ["2", "3", "4", "5", "6", "1"]
#: The keys pressed on each screen after its rows: help, close it again, next table or tab.
AFTER = ["question_mark", "escape", "tab"]
#: The screens every walk visits, whatever its world holds.
ALWAYS = {
    "Explain",
    "FollowScreen",
    "Help",
    "MovesScreen",
    "NeedsScreen",
    "OrgScreen",
    "PlacesScreen",
    "ProjectScreen",
    "VersionsScreen",
}
#: Per world, the keys pressed and the screens visited, recorded before issue #2671 made the walk quicker.
#: Since issue #1824 a row on Now opens the issue's flow, not its running session.
COVERED = {
    "full": (58, ALWAYS | {"FlowScreen", "HeldScreen", "IssueScreen"}),
    "empty": (41, ALWAYS),
    "one-of-each": (47, ALWAYS | {"FlowScreen", "IssueScreen"}),
}


class Walk:
    """One run of the view, keeping the keys pressed so a crash names its path."""

    def __init__(self, app: DevOrgTop, pilot: Pilot[None]) -> None:
        self.app = app
        self.pilot = pilot
        self.path: list[str] = []
        self.keys = 0
        self.screens: set[str] = set()

    def check(self) -> None:
        error = getattr(self.app, "_exception", None)
        if error is not None:
            msg = f"crash after keys {' '.join(self.path)}: {error!r}"
            raise AssertionError(msg) from error

    async def press(self, *keys: str) -> None:
        for key in keys:
            self.path.append(key)
            try:
                await self.pilot.press(key)
                await self.pilot.pause(0)  # the press has already waited for quiet
            except Exception as error:
                error.add_note(f"crash after keys {' '.join(self.path)}")
                raise
            self.check()
            self.keys += 1
            self.screens.add(type(self.app.screen).__name__)

    async def back_to(self, depth: int) -> None:
        for _ in range(10):
            if len(self.app.screen_stack) <= depth:
                return
            await self.press("escape")
        msg = f"Esc never led back after keys {' '.join(self.path)}"
        raise AssertionError(msg)


def _shown(widget: Widget) -> bool:
    """Whether the widget and every widget around it are shown: a hidden tab hides its tables."""
    return all(node.display for node in widget.ancestors_with_self if isinstance(node, Widget))


def _tables(app: DevOrgTop) -> list[str]:
    """The tables on the current screen, in the shown tab, that the cursor can reach."""
    return [t.id or "" for t in app.screen.query(DataTable) if t.can_focus and _shown(t)]


async def _rows(walk: Walk, depth: int, pressed: list[str]) -> None:
    """Enter on every row of every table shown (at most ``ROWS`` each), back after each."""
    for name in _tables(walk.app):
        rows = min(walk.app.screen.query_one(f"#{name}", DataTable).row_count, ROWS)
        seen: dict[str, int] = {}
        for row in range(rows):
            start = len(walk.path)
            table = walk.app.screen.query_one(f"#{name}", DataTable)
            # Rows of one kind (a key's letters, digits dropped) open one screen; a few of each will do.
            kind = "".join(c for c in str(table.ordered_rows[row].key.value) if not c.isdigit())
            seen[kind] = seen.get(kind, 0) + 1
            if seen[kind] > SAME_KIND:
                continue
            table.focus()
            table.move_cursor(row=row)
            walk.path.append(f"[{name} row {row}]")
            await walk.press("enter")
            await walk.back_to(depth)
            pressed.append(" ".join(walk.path[start:]))


async def _org(walk: Walk, org: int, pressed: list[str]) -> None:
    """The org screen: every row, help, next table, then each section and back."""
    walk.path[:] = ["<org>"]
    await _rows(walk, org, pressed)
    await walk.press(*AFTER)
    for key in SECTIONS:
        await walk.press(key)
        await walk.back_to(org)
    await walk.press("escape")
    pressed.append(" ".join(walk.path))


async def _project(walk: Walk, org: int, pressed: list[str]) -> None:
    """A project's screen: each tab's rows and help, Tab on to the next, then Esc and a section key."""
    walk.path[:] = ["<org>", "[hubs row 0]"]
    hubs = walk.app.screen.query_one("#hubs", DataTable)
    hubs.focus()
    hubs.move_cursor(row=0)
    await walk.press("enter")
    depth = len(walk.app.screen_stack)
    assert depth > org, "Enter on the org screen opens the first project"
    for tab in range(TABS):
        walk.path[:] = [f"<project tab {tab}>"]
        await _rows(walk, depth, pressed)
        await walk.press(*AFTER)
    await walk.press("escape")
    hubs.focus()
    await walk.press("enter", "3")
    await walk.back_to(org)
    pressed.append(" ".join(walk.path))


async def _walk(world_name: str) -> Walk:
    """One run of the view per world: the org screen, then a project's every tab."""
    world = real_trace_fixture.world(world_name)
    # As `dev-org top` runs it: real data read again, never simulated forward.
    app = DevOrgTop(world, refresh=lambda: real_trace_fixture.world(world_name))
    pressed: list[str] = []
    async with app.run_test(size=(170, 45)) as pilot:
        walk = Walk(app, pilot)
        await pilot.pause(0.2)
        org = len(app.screen_stack)
        await _org(walk, org, pressed)
        await _project(walk, org, pressed)
    return walk


@pytest.mark.parametrize("world_name", list(real_trace_fixture.TRACES))
def test_every_key_on_the_real_view_opens_without_a_crash(
    world_name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    real_trace_fixture.own_home(monkeypatch, tmp_path)
    walk = asyncio.run(_walk(world_name))
    assert (walk.keys, walk.screens) == COVERED[world_name], "the walk covers what it always did"
