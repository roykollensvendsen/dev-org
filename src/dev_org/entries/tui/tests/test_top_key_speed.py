"""dev-org top leaves its tables alone when nothing changed (issue #1356).

After issue #1339 the world was quick to build, but every refresh still rebuilt
each table and restyled the screen. These tests count the rebuilds and time
each key on the recorded trace of issue #1339.
"""

from __future__ import annotations

import asyncio
import functools
import time
from typing import TYPE_CHECKING

import pytest
from textual.widgets import DataTable

from dev_org.entries.commands.follow import follow_document
from dev_org.entries.tui import command, widgets
from dev_org.entries.tui.tests.test_top_live_refresh import NOW, _write_big
from dev_org.entries.tui.top import DevOrgTop
from dev_org.foundation.state.trace_records.trace_tail import TraceTail

if TYPE_CHECKING:
    import pathlib

    from dev_org.entries.tui.world import World

# The keys the owner times: Enter opens the project row and Esc comes back, Tab
# moves to the next table, then each section key.
KEYS = ("enter", "escape", "tab", "1", "2", "3", "4", "5", "6")
LIMIT = 0.2
#: Five rounds, since three still caught Enter and 2 at 0.24 s in a loaded full-suite run (issue #1348).
ROUNDS = 5
#: On 20 December Enter took 0.204 s in all five rounds beside the full suite and
#: other deliveries, and 0.13 s alone: the neighbours' load lasts longer than five
#: rounds. A still-slow key gets more rounds, a pause apart, until this many seconds.
LOADED_BUDGET = 60.0
PAUSE = 2.0


@functools.cache
def _tail(tmp_path: pathlib.Path) -> TraceTail:
    """One reader of the big trace per test, kept across its rounds (issue #2713).

    A fresh reader parses all 300 000 lines again, 5 s of each round; a kept one
    reads only lines added since, so a new view per round costs little.
    """
    trace = tmp_path / "follow.jsonl"
    if not trace.exists():
        _write_big(trace, 300_000)
    return TraceTail(trace)


def _app(tmp_path: pathlib.Path) -> DevOrgTop:
    tail = _tail(tmp_path)

    def world() -> World:
        return command.world_from(follow_document(tail, NOW), NOW)

    app = DevOrgTop(world(), refresh=world)

    async def no_quality() -> dict[str, object]:
        # The Quality tab would read the quality document kept on this machine, which
        # differs from machine to machine (issue #1668). Its drawing is timed in
        # test_tui_quality with a fixed document; here a Tab times only the tab itself.
        return {}

    app.quality_reader = no_quality  # type: ignore[attr-defined]
    return app


def _refills(app: DevOrgTop) -> int:
    return sum(widgets.refills(t) for t in app.screen.query(DataTable))


async def _settle(app: DevOrgTop) -> None:
    """Wait until the background refresh is done and the screen drew the new world."""
    for _ in range(500):
        if not app.refreshing:
            break
        await asyncio.sleep(0.01)
    _draw(app)


def _draw(app: DevOrgTop) -> None:
    """Draw the shown screen from the world as it is now."""
    screen = app.screen
    assert isinstance(screen, widgets.Base)
    screen.refresh_all()


def test_five_refreshes_without_new_lines_refill_no_table(tmp_path: pathlib.Path) -> None:
    app = _app(tmp_path)

    async def run() -> tuple[int, int]:
        async with app.run_test(size=(160, 50)) as pilot:
            await pilot.pause()
            _draw(app)
            before = _refills(app)
            assert before > 0, "the first draw filled the tables"
            for _ in range(5):
                app.tick()
                await _settle(app)
                await pilot.pause()
            return before, _refills(app)

    before, after = asyncio.run(run())
    assert after == before, f"{after - before} tables were refilled with nothing new"


@pytest.mark.speed
def test_tab_enter_esc_and_the_section_keys_each_answer_within_a_fifth_of_a_second(
    tmp_path: pathlib.Path,
) -> None:
    async def run(app: DevOrgTop) -> tuple[dict[str, float], dict[str, float], list[str]]:
        took: dict[str, float] = {}
        wall: dict[str, float] = {}
        seen: list[str] = []
        async with app.run_test(size=(160, 50)) as pilot:
            await pilot.pause()  # the first draw of the overview is paid before timing
            # The project screen is built on its first visit and kept, so a visit is paid too.
            await pilot.press("enter", "escape")
            await pilot.pause()
            for key in KEYS:
                started, cpu = time.perf_counter(), time.process_time()
                await pilot.press(key)
                await pilot.pause()
                took[key] = time.process_time() - cpu
                wall[key] = time.perf_counter() - started
                focused = app.focused.id if app.focused else None
                seen.append(f"{type(app.screen).__name__}:{focused}")
        return took, wall, seen

    # Processor time of the whole process (every thread), not the wall clock:
    # beside the full parallel suite the wall clock measures the machine's load,
    # and on 18 December it put Enter and keys 2, 3 and 6 past 0.2 s in all five
    # rounds while the keys took 0.14 s alone, on main as on the branch (issue #1624).
    # A key is still slow only if it is slow in every round.
    best: dict[str, float] = {}
    wall: dict[str, float] = {}
    deadline = time.monotonic() + LOADED_BUDGET
    rounds = 0
    while rounds < ROUNDS or time.monotonic() < deadline:
        if rounds >= ROUNDS:
            time.sleep(PAUSE)
        took, wall, seen = asyncio.run(run(_app(tmp_path)))
        rounds += 1
        best = {k: min(t, best.get(k, t)) for k, t in took.items()}
        if all(t < LIMIT for t in best.values()):
            break
    took = best
    # Each key really did something: Enter opened the project, Esc came back,
    # Tab moved to the places table, and each section key showed its screen.
    assert seen[:3] == ["ProjectScreen:now_t", "OrgScreen:hubs", "OrgScreen:places"], seen
    assert [s.split(":")[0] for s in seen[3:]] == [
        "OrgScreen",
        "PlacesScreen",
        "NeedsScreen",
        "FollowScreen",
        "MovesScreen",
        "VersionsScreen",
    ], seen
    slow = {k: round(t, 3) for k, t in took.items() if t >= LIMIT}
    assert not slow, (
        f"keys over {LIMIT} s of processor time in {rounds} rounds: {slow} (all: {took}; wall clock: {wall})"
    )
