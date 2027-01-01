"""Tab on a project screen answers within 0.2 s on the big trace (issue #1375).

A project screen fills all six tabs on each refresh, so moving between them
only shows rows that are already there. These tests time each Tab on the
recorded trace of issue #1339 and check that a Tab rebuilds nothing.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

import pytest
from textual.widgets import DataTable, Static, TabbedContent

from dev_org.entries.tui import screens, widgets
from dev_org.entries.tui.tests.test_top_key_speed import LIMIT, ROUNDS, _app

if TYPE_CHECKING:
    import pathlib

    from dev_org.entries.tui.top import DevOrgTop

TABS = ("board", "flow", "history", "stats", "quality", "upkeep", "where", "settings", "now")


def _shown(app: DevOrgTop) -> list[tuple[str, int, tuple[str, ...], tuple[int, ...]]]:
    """Each table's id, refill count, row keys and cursor on the shown screen."""
    out = []
    for t in app.screen.query(DataTable):
        if t.id in ("quality_t", "upkeep_t"):
            # Its rows arrive from its own reader on the first visit, not from a refresh
            # (issue #1668); test_tui_quality times its keys and counts its reads.
            continue
        keys = tuple(str(k.value) for k in t.rows)
        out.append((t.id or "", widgets.refills(t), keys, tuple(t.cursor_coordinate)))
    return out


def _rows(
    shown: list[tuple[str, int, tuple[str, ...], tuple[int, ...]]],
) -> list[tuple[str, tuple[str, ...], tuple[int, ...]]]:
    """Each table's id, row keys and cursor, without its refill count."""
    return [(table, keys, cursor) for table, _refills, keys, cursor in shown]


def _open_project(app: DevOrgTop) -> screens.ProjectScreen:
    screen = app.screen
    assert isinstance(screen, screens.ProjectScreen), type(screen).__name__
    return screen


@pytest.mark.speed
def test_each_tab_on_a_project_screen_answers_within_a_fifth_of_a_second(tmp_path: pathlib.Path) -> None:
    app = _app(tmp_path)

    wall: dict[str, float] = {}

    async def run() -> tuple[dict[str, float], list[str]]:
        took: dict[str, float] = {}
        active: list[str] = []
        async with app.run_test(size=(160, 50)) as pilot:
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            screen = _open_project(app)
            for tab in TABS:
                started, cpu = time.perf_counter(), time.process_time()
                await pilot.press("tab")
                await pilot.pause()
                took[tab] = time.process_time() - cpu
                wall[tab] = time.perf_counter() - started
                active.append(screen.query_one("#tabs", TabbedContent).active)
        return took, active

    # Processor time of the whole process, not the wall clock, as in
    # test_top_key_speed (issue #1624): beside the full parallel suite on
    # 18 December the wall clock put Stats and Where at 0.21 s in all five
    # rounds, while every Tab passed alone. A Tab is still slow only if it is
    # slow in every round (issue #1402).
    best: dict[str, float] = {}
    for round_number in range(ROUNDS):
        if round_number:
            app = _app(tmp_path)
        took, active = asyncio.run(run())
        best = {k: min(t, best.get(k, t)) for k, t in took.items()}
        if all(t < LIMIT for t in best.values()):
            break
    took = best
    assert active == list(TABS), active
    slow = {k: round(t, 3) for k, t in took.items() if t >= LIMIT}
    assert not slow, f"tabs over {LIMIT} s of processor time: {slow} (all: {took}; wall clock: {wall})"


def test_a_tab_rebuilds_no_rows_and_keeps_rows_and_cursor_as_a_refresh_draws_them(
    tmp_path: pathlib.Path,
) -> None:
    app = _app(tmp_path)

    async def run() -> None:
        async with app.run_test(size=(160, 50)) as pilot:
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            screen = _open_project(app)
            # Count the row builds made while a Tab is handled; the screen's own
            # one-second refresh may build them too, and that is a refresh.
            builds: list[int] = []
            in_tab = [False]
            real_body, real_after = screen.update_body, screen.after_tab

            def counted(w: int) -> None:
                if in_tab[0]:
                    builds.append(w)
                real_body(w)

            def counted_tab() -> None:
                in_tab[0] = True
                try:
                    real_after()
                finally:
                    in_tab[0] = False

            screen.update_body = counted  # type: ignore[method-assign]
            screen.after_tab = counted_tab  # type: ignore[method-assign]
            await pilot.press("down")
            await pilot.pause()
            for tab in TABS:
                before = _shown(app)
                await pilot.press("tab")
                await pilot.pause()
                after_tab = _shown(app)
                assert builds == [], f"Tab to {tab} built the rows again"
                # What a full refresh would draw is what the Tab already shows.
                # The refill counts are left out: under load the one-second
                # refresh can refill a table between two looks, and the empty
                # build list above already proves the Tab itself refilled none.
                screen.refresh_all()
                await pilot.pause()
                assert _rows(_shown(app)) == _rows(after_tab) == _rows(before), tab
                assert screen.command == screen.CMDS[tab].format(p=screen.project)
                builds.clear()

    asyncio.run(run())


def test_the_command_line_under_a_project_screen_names_the_open_tabs_command(
    tmp_path: pathlib.Path,
) -> None:
    app = _app(tmp_path)
    shown: dict[str, str] = {}

    async def run() -> None:
        async with app.run_test(size=(160, 50)) as pilot:
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            screen = _open_project(app)
            for tab in TABS:
                await pilot.press("tab")
                await pilot.pause()
                shown[tab] = str(screen.query_one("#cmd", Static).content)
            shown["project"] = screen.project

    asyncio.run(run())
    project = shown.pop("project")
    wrong = {t: s for t, s in shown.items() if screens.ProjectScreen.CMDS[t].format(p=project) not in s}
    assert not wrong, wrong
