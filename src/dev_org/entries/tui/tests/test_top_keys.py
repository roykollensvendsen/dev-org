""":mod:`dev_org.entries.tui.app` moves within a screen and narrows it (issue #957, part of issue #780).

Tab and Shift+Tab move the cursor between the tables of a screen without
ever changing level, the filters that are on show on every screen (``0``
clears them, ``p``/``P`` step the project filter, ``l``/``L`` the place one),
and no key needs AltGr on a Norwegian keyboard. Drawing stays a pure function
from documents, so these tests need no terminal.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from textual.pilot import Pilot
from textual.widgets import DataTable, Static

from dev_org.entries.cli import cli_view
from dev_org.entries.tui import app, command, dialogs, screens, sections
from dev_org.entries.tui.keybar import KeyBar
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import World

SNAPSHOTS = Path(__file__).parent / "snapshots" / "top-keys"
ANSI = re.compile(r"\033\[[0-9;?]*[a-zA-Z]")

READ = datetime(2026, 12, 15, 14, 32, tzinfo=UTC)


def _item(issue: int, title: str, state: str, **extra: object) -> dict[str, object]:
    return {
        "issue": issue,
        "title": title,
        "state": state,
        "detail": state,
        "started_at": None,
        **extra,
    }


# The status document names one project (dev-org) and three running issues on
# three different places, so both filters have something real to step through.
STATUS = cli_view.view_document(
    "status",
    read_at=READ,
    body={
        "project": "dev-org",
        "loop": {"state": "running", "at": None, "cause": None},
        "sources": [],
        "blocks": {
            "running": {
                "at_once": 4,
                "items": [
                    _item(744, "Retry after the engine closed", "running", where={"node": "hub"}),
                    _item(745, "Rebuild on the rented box", "running", where={"node": "trajrl›tee-h07"}),
                    _item(746, "Pack a release", "running", where={"node": "laptop"}),
                ],
            },
            "checking": {"items": []},
            "next": {
                "ready": 1,
                "waiting": 0,
                "picked": 762,
                "items": [_item(762, "Watch moves the rig", "ready")],
            },
            "today": {"failed": 1, "partial": 0, "items": [_item(756, "tmux only on request", "failed")]},
        },
        "needs_you": {"count": 0, "complete": True, "items": []},
    },
)
PLACES = cli_view.view_document(
    "places",
    read_at=READ,
    body={
        "project": "dev-org",
        "places": [
            {
                "name": "hub",
                "lanes": {"busy": 1, "at_once": 4},
                "issues": [744],
                "spend": {"spent_usd": 9.1, "cap_usd": 20.0, "window_hours": 24},
            },
            {
                "name": "trajrl›tee-h07",
                "lanes": {"busy": 1, "at_once": None},
                "issues": [745],
                "spend": {"spent_usd": 0.0, "cap_usd": None, "window_hours": 24},
            },
            {
                "name": "remote›laptop",
                "lanes": {"busy": 1, "at_once": None},
                "issues": [746],
                "spend": {"spent_usd": 0.0, "cap_usd": None, "window_hours": 24},
            },
        ],
    },
)


def _top(**overrides: Any) -> app.Top:
    return app.Top(status=STATUS, places=PLACES, **overrides)


def _lines(top: app.Top, width: int = 120) -> str:
    return ANSI.sub("", "\n".join(app.draw(top, app.Pen(width=width, colour=False))))


# --------------------------------------------------- Tab / Shift+Tab among tables


def test_tab_moves_between_the_overview_tables_without_another_level() -> None:
    top = _top()
    assert top.target == 0  # the project table is first
    after_tab = app.press(top, "tab")
    assert after_tab.target == 1  # the places table
    assert after_tab.depth == top.depth == 0  # never to another level
    assert app.press(after_tab, "shift-tab").target == 0
    assert app.press(_top(target=1), "tab").target == 0  # Tab wraps forward


def test_after_tab_the_cursor_is_on_a_visible_row() -> None:
    pen = app.Pen(width=80, colour=True)
    project_lines = app.draw(_top(), pen)
    # Move to the places table; the cursor stays on a visible place row.
    place_top = app.press(app.press(_top(), "tab"), "down")
    place_lines = app.draw(place_top, pen)
    # The project row is lit on the project table, a place row on the places table.
    assert "\x1b[7m" in project_lines[5]
    lit = [line for line in place_lines if "\x1b[7m" in line]
    assert any("trajrl›tee-h07" in line for line in lit)


def test_tab_does_nothing_on_a_single_table_and_never_leaves_the_level() -> None:
    for depth in (1, 2, 3):  # board, issue and session each hold one table
        here = _top(depth=depth)
        assert app.press(here, "tab") == here
        assert app.press(here, "shift-tab") == here


def test_enter_opens_or_says_there_is_nothing_to_open_after_tab() -> None:
    top = _top()
    board = app.press(top, "enter")
    issue = app.press(board, "enter")
    assert issue.level == "issue"
    session = app.press(issue, "enter")
    assert session.level == "session"
    deepest = app.press(session, "enter")
    assert deepest.depth == session.depth
    assert deepest.note == "nothing to open"


def test_enter_on_a_place_row_opens_the_board_narrowed_to_that_place() -> None:
    top = app.press(app.press(_top(), "tab"), "down")  # the places table, second row
    board = app.press(top, "enter")
    assert board.level == "board"
    assert board.place_filter == "trajrl›tee-h07"
    assert [item["issue"] for item in app.board_items(board)] == [745]


def test_a_filter_puts_the_board_cursor_back_on_a_visible_row() -> None:
    board = app.press(_top(), "enter")
    for _ in range(4):
        board = app.press(board, "down")  # the last of five issues
    narrowed = app.press(board, "l")  # hub: three issues, an issue with no place counts as the hub
    lit = [line for line in app.draw(narrowed, app.Pen(width=80, colour=True)) if "\x1b[7m" in line]
    assert any("#756" in line for line in lit)
    assert app.picked_issue(narrowed) == app.board_items(narrowed)[0]


@pytest.mark.parametrize("keys", [["tab"], ["tab", "down"], ["tab", "shift-tab"]])
def test_each_tab_step_renders_the_overview_with_the_cursor_on_a_row(keys: list[str]) -> None:
    top = _top()
    for key in keys:
        top = app.press(top, key)
    drawn = _lines(top, width=80) + "\n"
    path = SNAPSHOTS / f"overview-{'-'.join(keys)}.txt"
    if os.environ.get("UPDATE_SNAPSHOTS"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(drawn, encoding="utf-8")
    assert drawn == path.read_text(encoding="utf-8")
    assert top.depth == 0
    assert sum(line.startswith(">") for line in drawn.splitlines()) == 1  # one cursor row


# ---------------------------------------------------------------- filters


def test_p_steps_the_project_filter_and_back() -> None:
    top = _top()
    assert top.project_filter is None
    on = app.press(top, "p")
    assert on.project_filter == "dev-org"
    assert "p dev-org" in _lines(on)
    assert app.press(on, "p").project_filter is None  # one project, so back to none
    assert app.press(app.press(top, "p"), "P").project_filter is None


def test_l_steps_the_place_filter_and_back() -> None:
    top = _top()
    hub = app.press(top, "l")
    assert hub.place_filter == "hub"
    trajrl = app.press(hub, "l")
    assert trajrl.place_filter == "trajrl›tee-h07"
    laptop = app.press(trajrl, "l")
    assert laptop.place_filter == "remote›laptop"
    assert app.press(laptop, "l").place_filter is None  # wraps back to none
    assert app.press(_top(), "L").place_filter == "remote›laptop"  # L goes around the other way
    assert app.press(hub, "L").place_filter is None


def test_zero_clears_every_filter_and_says_so() -> None:
    top = app.press(app.press(_top(), "p"), "l")
    cleared = app.press(top, "0")
    assert cleared.project_filter is None
    assert cleared.place_filter is None
    assert cleared.note == "filters cleared"
    assert "filter: none" in _lines(app.press(top, "0"))


def test_the_filters_that_are_on_show_on_every_level() -> None:
    for depth in range(len(app.LEVELS)):
        here = _top(depth=depth, project_filter="dev-org", place_filter="hub")
        assert "p dev-org · l hub" in _lines(here)


def test_a_place_filter_narrows_the_board_to_that_place() -> None:
    top = app.press(_top(), "l")  # hub
    top = app.press(top, "l")  # trajrl
    top = app.press(top, "l")  # remote›laptop, the last place
    top = app.press(app.press(top, "enter"), "esc")
    assert [item["issue"] for item in app.board_items(top)] == [746]


def test_a_place_filter_hides_rows_until_its_matches() -> None:
    top = app.press(app.press(_top(), "l"), "l")  # the second place: trajrl
    top = app.press(app.press(top, "enter"), "esc")
    assert [item["issue"] for item in app.board_items(top)] == [745]


def test_no_key_needs_altgr_on_a_norwegian_keyboard() -> None:
    # The keys the screens answer to sit on a plain Norwegian QWERTY row; the
    # demo's ``!`` and ``0``'s siblings that would need AltGr are left out.
    held: set[str] = set()
    for depth in range(len(app.LEVELS)):
        for key in app.keys_of(_top(depth=depth)):
            held.add(key.key)
    assert {"0", "p/P", "l/L", "r", "q"} <= held
    assert not {"!", "@"} & held


# ------------------------------------------------ snapshot of each filter step


@pytest.mark.parametrize("keys", [["p"], ["P"], ["l"], ["l", "l"], ["l", "0"]])
def test_each_filter_key_renders_the_board_with_the_filter_line(keys: list[str]) -> None:
    top = _top()
    for key in keys:
        top = app.press(top, key)
    top = app.press(top, "enter")  # the board, where the narrowing shows
    drawn = _lines(top, width=80) + "\n"
    name = "-".join("clear" if k == "0" else k for k in keys)
    path = SNAPSHOTS / f"filter-{name}.txt"
    if os.environ.get("UPDATE_SNAPSHOTS"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(drawn, encoding="utf-8")
    assert drawn == path.read_text(encoding="utf-8")
    for line in drawn.splitlines():
        assert cli_view.display_width(ANSI.sub("", line)) <= 80, line


# ------------------------------------- the same keys in the Textual view (issue #1232)

WIDE = (220, 50)
Steps = Callable[[Any, Pilot[Any]], Awaitable[None]]
SECTIONS = [
    ("2", sections.PlacesScreen),
    ("3", sections.NeedsScreen),
    ("4", sections.FollowScreen),
    ("5", sections.MovesScreen),
    ("6", sections.VersionsScreen),
]


async def _number_keys_open_each_section_and_1_comes_home(view: Any, pilot: Pilot[Any]) -> None:
    for key, shown in SECTIONS:  # a number key opens its section from any other
        await pilot.press(key)
        await pilot.pause()
        assert isinstance(view.screen, shown), key
    await pilot.press("1")
    await pilot.pause()
    assert isinstance(view.screen, screens.OrgScreen)


async def _enter_opens_the_picked_hub_and_esc_goes_back(view: Any, pilot: Pilot[Any]) -> None:
    await pilot.press("enter")
    await pilot.pause()
    assert isinstance(view.screen, screens.ProjectScreen)
    await pilot.press("escape")
    await pilot.pause()
    assert isinstance(view.screen, screens.OrgScreen)
    await pilot.press("escape")  # the overview is the outermost level
    await pilot.pause()
    assert isinstance(view.screen, screens.OrgScreen)


async def _tab_and_shift_tab_move_between_the_overview_tables(view: Any, pilot: Pilot[Any]) -> None:
    hubs = view.screen.query_one("#hubs", DataTable)
    places = view.screen.query_one("#places", DataTable)
    assert hubs.has_focus
    await pilot.press("tab")
    await pilot.pause()
    assert places.has_focus
    assert isinstance(view.screen, screens.OrgScreen)  # never another level
    await pilot.press("shift+tab")
    await pilot.pause()
    assert hubs.has_focus


async def _filter_keys_step_each_filter_and_0_clears_them(view: Any, pilot: Pilot[Any]) -> None:
    projects = [hub.project for hub in view.world.hubs]
    places = list(view.world.places)
    await pilot.press("p")
    assert view.project_filter == projects[0]
    await pilot.press("P")
    assert view.project_filter is None
    await pilot.press("P")
    assert view.project_filter == projects[-1]
    await pilot.press("l")
    assert view.place_filter == places[0]
    await pilot.press("L")
    assert view.place_filter is None
    await pilot.press("L")
    assert view.place_filter == places[-1]
    await pilot.press("0")
    await pilot.pause()
    assert view.project_filter is None
    assert view.place_filter is None


def _key_bar(view: Any) -> str:
    """The key bar as text: each key with what it does, and each group's name."""
    bar: KeyBar = view.screen.query_one(KeyBar)
    return bar.line().plain


async def _key_bar_names_every_key_and_what_it_does(view: Any, _pilot: Pilot[Any]) -> None:
    bar = _key_bar(view)
    shown = bar.split()
    for key in ("1", "2", "3", "4", "5", "6", "p", "P", "l", "L", "0", "⏎", "esc", "tab", "shift+tab"):
        assert key in shown, (key, bar)
    for does in ("sections", "project filter", "place filter", "clear filters", "open", "back", "tables"):
        assert does in bar, (does, bar)
    assert "= dev-org status --org" in str(view.screen.query_one("#cmd", Static).render())


STEPS: list[Steps] = [
    _key_bar_names_every_key_and_what_it_does,
    _tab_and_shift_tab_move_between_the_overview_tables,
    _filter_keys_step_each_filter_and_0_clears_them,
    _enter_opens_the_picked_hub_and_esc_goes_back,
    _number_keys_open_each_section_and_1_comes_home,
]


def test_textual_top_answers_every_key_and_names_it_in_the_key_bar() -> None:
    """One run of the view walks every key in turn; a fresh app per key made the view's tests too slow."""

    async def go() -> None:
        view: Any = DevOrgTop(World())
        async with view.run_test(size=WIDE) as pilot:
            view.speed = 0
            await pilot.pause()
            for step in STEPS:
                await step(view, pilot)

    asyncio.run(go())


# ------------------------------------------------ off a terminal: plain text once


def test_piped_top_prints_the_screen_once_as_plain_text_and_exits(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(command, "read_documents", lambda: (STATUS, PLACES))
    monkeypatch.setattr(command, "read_health", dict)

    def never(*_args: object, **_kwargs: object) -> int:
        pytest.fail("the interactive view started")

    monkeypatch.setattr(DevOrgTop, "run", never)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False)
    assert command.top(argparse.Namespace()) == 0
    out = capsys.readouterr().out
    assert out.strip()
    assert "\x1b" not in out  # no colour, no cursor moves
    assert out.count("dev-org status") >= 1
    assert out.count(out.splitlines()[0]) == 1  # the screen is printed once


# ------------------------------------------------ ? opens the help of its own mode


def _help_text(*, real: bool) -> str:
    """Press ? on the overview and read the help it opens."""

    async def go() -> str:
        world = World()
        world.real = real
        view: Any = DevOrgTop(world)
        async with view.run_test(size=WIDE) as pilot:
            view.speed = 0
            await pilot.press("question_mark")
            await pilot.pause()
            assert isinstance(view.screen, dialogs.Help)
            return str(view.screen.query_one(Static).render())

    return asyncio.run(go())


def test_help_in_the_real_view_is_titled_for_live_data_without_demo_keys() -> None:
    text = _help_text(real=True)
    assert text.startswith("dev-org top · live data from dev-org")
    assert "made-up" not in text
    assert "simulate" not in text
    assert "nothing here" not in text
    for key in ("1 2 3 4 5 6", "Enter / Esc", "p / P", "l / L", "0", "q"):
        assert f" {key:<12}" in text, key
    for key in ("x / u", "+ / -"):
        assert f" {key:<12}" not in text, key


def test_help_in_the_demo_keeps_its_title_and_every_demo_key() -> None:
    text = _help_text(real=False)
    assert text.startswith("dev-org top · demo on made-up data")
    for key in ("1 2 3 4 5 6", "x / u", "+ / -", "q"):
        assert f" {key:<12}" in text, key
    assert "nothing here\ntalks to dev-org, GitHub or any machine." in text
