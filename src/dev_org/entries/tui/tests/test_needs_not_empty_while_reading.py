"""Needs you and the header never claim an empty answer before the first read (issue #1566).

The owner was told "Nothing waits for you" and "0 merged today" for about
25 seconds while three pull requests were held, because the screen drew the
empty world the view starts with as if it were the truth.
"""

from __future__ import annotations

import asyncio
import threading
from typing import TYPE_CHECKING

from textual.widgets import Static

from dev_org.entries.tui import command
from dev_org.entries.tui.top import DevOrgTop

if TYPE_CHECKING:
    from dev_org.entries.tui.world import World


def _filled() -> World:
    world = command.world_from({})
    world.needs = [("dev-org", "PR #7", "held for you: protected", 3)]
    return world


def _run(section: str, look) -> tuple[object, object]:
    """Draw ``section`` with a reader held back, look, release it, and look again."""
    gate = threading.Event()

    def slow_read() -> World:
        gate.wait(10)
        return _filled()

    app = DevOrgTop(command.world_from({}), refresh=slow_read)

    async def go() -> tuple[object, object]:
        async with app.run_test(size=(120, 40)) as pilot:
            app.action_go(section)
            await pilot.pause()
            before = look(app)
            gate.set()
            for _ in range(100):
                await pilot.pause(0.05)
                if app.read_done:
                    break
            app.screen.update_body(120)
            await pilot.pause()
            return before, look(app)

    return asyncio.run(go())


def _needs_line(app: DevOrgTop) -> str:
    line = app.screen.query_one("#no-needs", Static)
    return str(line.content) if line.display else ""


def test_needs_you_says_it_is_reading_until_the_first_read_has_finished() -> None:
    before, after = _run("needs", _needs_line)
    assert "Nothing waits for you" not in before
    assert "Reading what waits for you since" in before
    assert "Reading" not in after
    assert "Nothing waits for you" not in after


def test_header_counts_show_an_ellipsis_rather_than_zero_until_read() -> None:
    before, after = _run("needs", lambda app: app.screen.strip(120).plain)
    assert "… merged today" in before
    assert "0 merged today" not in before
    assert "… merged today" not in after
    assert "merged today" in after
