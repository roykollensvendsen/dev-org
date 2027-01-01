"""The Needs you screen lists the pull requests held for the operator (issue #1419).

On 17 Dec the screen said nothing waits while PR #1415 was held with
``needs:human``: the screen read only the trace. These tests draw the real
view with a held pull request and without one.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from textual.widgets import DataTable, Static

from dev_org.entries.tui import command
from dev_org.entries.tui.sections import NO_NEEDS
from dev_org.entries.tui.top import DevOrgTop
from dev_org.service.journal.follow import needs

if TYPE_CHECKING:
    from dev_org.entries.tui.world import World

NOW = datetime(2026, 12, 17, 18, 52, tzinfo=UTC)
HELD = {
    "number": 1415,
    "title": "Try the new board colours",
    "labels": [{"name": "needs:human"}],
    "createdAt": "2026-12-17T17:22:00Z",
}
NOT_HELD = {
    "number": 1416,
    "title": "Ordinary",
    "labels": [{"name": "type:feature"}],
    "createdAt": "2026-12-17T18:00:00Z",
}


def _cells(table: DataTable[Any]) -> list[str]:
    return [str(cell) for row in range(table.row_count) for cell in table.get_row_at(row)]


def _world(held: list[dict[str, object]]) -> World:
    return command.world_from({"records": []}, NOW, held)


def _draw(world: World) -> dict[str, Any]:
    app = DevOrgTop(world, refresh=lambda: world)

    async def walk() -> dict[str, Any]:
        async with app.run_test(size=(140, 40)) as pilot:
            app.speed = 0
            await pilot.pause()
            hubs = _cells(app.screen.query_one("#hubs", DataTable))
            org: Any = app.screen
            strip = str(org.strip(140))
            app.action_go("needs")
            await pilot.pause()
            screen = app.screen
            return {
                "hubs": hubs,
                "strip": strip,
                "rows": _cells(screen.query_one("#nd", DataTable)),
                "empty_shown": screen.query_one("#no-needs", Static).display,
            }

    return asyncio.run(walk())


def test_a_held_pr_shows_its_number_title_why_and_wait() -> None:
    world = _world([HELD, NOT_HELD])
    drawn = _draw(world)
    rows = drawn["rows"]
    assert "PR #1415 Try the new board colours" in rows
    assert needs.HELD_WHY == "held for you to try"
    assert "held for you to try" in rows
    assert "90m" in rows
    assert not any("1416" in cell for cell in rows)
    assert drawn["empty_shown"] is False


def test_the_header_count_includes_held_prs() -> None:
    world = _world([HELD])
    drawn = _draw(world)
    assert "?1" in drawn["hubs"]
    assert " ?1 " in str(drawn["strip"])
    assert len(world.needs) == 1


def test_with_nothing_held_the_screen_still_says_nothing_waits() -> None:
    world = _world([NOT_HELD])
    drawn = _draw(world)
    assert drawn["rows"] == []
    assert drawn["empty_shown"] is True
    assert "Nothing waits for you" in NO_NEEDS


def test_the_live_view_reads_the_held_prs_it_is_given() -> None:
    world = command.live(lambda _now: {"records": []}, now=NOW, held=lambda: [HELD])
    assert world.needs == [("dev-org", "PR #1415 Try the new board colours", needs.HELD_WHY, 90)]


def test_a_board_read_is_reused_until_it_grows_old() -> None:
    calls: list[int] = []

    def read() -> list[dict[str, object]]:
        calls.append(1)
        return [HELD]

    cached = needs.reused(read, seconds=3600)
    assert cached() == cached() == [HELD]
    assert len(calls) == 1
