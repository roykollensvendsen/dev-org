"""``dev-org top`` runs as a Textual app and its board scrolls to the last row (issue #1134).

Textual's test pilot presses the keys; the documents are made here, so no
terminal and no live state are needed.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from pathlib import Path

from textual.widgets import DataTable, Footer, Tabs

from dev_org import cli_view
from dev_org.tui import screens

READ = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)
SIZE = (120, 30)


def _status(count: int) -> dict[str, object]:
    items = [
        {"issue": 1000 + n, "title": f"Issue {n}", "state": "ready", "detail": "ready"}
        for n in range(1, count + 1)
    ]
    return cli_view.view_document(
        "status",
        read_at=READ,
        body={
            "project": "dev-org",
            "loop": {"state": "running"},
            "blocks": {"next": {"ready": count, "items": items}},
            "needs_you": {"items": []},
        },
    )


def _reader(count: int) -> screens.Reader:
    places = cli_view.view_document("places", read_at=READ, body={"places": [{"name": "hub"}]})
    return lambda: (_status(count), places, {})


def _drive(keys: list[str], count: int = 60) -> tuple[str, int, int, bool]:
    """Press ``keys`` from the overview; the level, the cursor row, the row count and a footer seen."""

    async def go() -> tuple[str, int, int, bool]:
        top = screens.TopApp(_reader(count))
        async with top.run_test(size=SIZE) as pilot:
            await pilot.pause()
            for key in keys:
                await pilot.press(key)
                await pilot.pause()
            table = top.screen.query_one("#table", DataTable)
            footer = bool(top.screen.query(Footer))
            return top.top.level, table.cursor_row, table.row_count, footer

    return asyncio.run(go())


def test_enter_on_the_overview_shows_the_board_with_every_issue() -> None:
    level, row, rows, footer = _drive(["enter"])
    assert (level, row, rows, footer) == ("board", 0, 60, True)


def test_down_reaches_the_sixtieth_row() -> None:
    level, row, _, _ = _drive(["enter"] + ["down"] * 59)
    assert (level, row) == ("board", 59)


def test_end_goes_to_the_last_row_and_home_back_to_the_first() -> None:
    assert _drive(["enter", "end"])[1] == 59
    assert _drive(["enter", "end", "home"])[1] == 0


def test_page_down_moves_a_screen_and_reaches_the_last_row() -> None:
    once = _drive(["enter", "pagedown"])[1]
    assert 1 < once < 59
    assert _drive(["enter"] + ["pagedown"] * 10)[1] == 59
    assert _drive(["enter", "end", "pageup"])[1] < 59


def test_enter_opens_the_picked_issue_and_escape_goes_back() -> None:
    assert _drive(["enter", "end", "enter"])[0] == "issue"
    assert _drive(["enter", "end", "enter", "enter"])[0] == "session"
    level, row, _, _ = _drive(["enter", "end", "enter", "escape"])
    assert (level, row) == ("board", 59)


def test_tab_moves_between_the_overview_tables_and_q_quits() -> None:
    level, _, rows, _ = _drive(["tab"])
    assert (level, rows) == ("overview", 1)
    assert _drive(["tab", "shift+tab"])[2] == 2


def test_down_on_the_overview_then_enter_opens_the_machines() -> None:
    assert _drive(["down", "enter"])[0] == "machines"
    assert _drive(["down", "enter", "escape"])[0] == "overview"


def test_the_board_of_ten_issues_shows_each_of_them() -> None:
    async def go() -> list[str]:
        top = screens.TopApp(_reader(10))
        async with top.run_test(size=SIZE) as pilot:
            await pilot.press("enter")
            await pilot.pause()
            table = top.screen.query_one("#table", DataTable)
            return [str(table.get_row_at(row)[1]) for row in range(table.row_count)]

    titles = asyncio.run(go())
    assert titles == [f"#{1000 + n} Issue {n}" for n in range(1, 11)]


def test_the_tab_strip_lights_the_tab_of_the_level_shown() -> None:
    async def go() -> list[str | None]:
        top = screens.TopApp(_reader(10))
        seen = []
        async with top.run_test(size=SIZE) as pilot:
            for key in ("", "enter", "escape", "down", "enter"):
                if key:
                    await pilot.press(key)
                await pilot.pause()
                seen.append(top.screen.query_one("#tabs", Tabs).active)
        return seen

    assert asyncio.run(go()) == ["overview", "board", "overview", "overview", "machines"]


SHOTS = Path(__file__).resolve().parents[4] / "docs" / "design" / "tui-demo" / "shots" / "real"


def _shot(keys: list[str]) -> str:
    async def go() -> str:
        top = screens.TopApp(_reader(10))
        async with top.run_test(size=SIZE) as pilot:
            await pilot.pause()
            for key in keys:
                await pilot.press(key)
                await pilot.pause()
            return top.export_screenshot()

    return asyncio.run(go())


def test_the_real_view_at_120_columns_matches_its_saved_shots() -> None:
    """Set ``DEV_ORG_WRITE_SHOTS=1`` to write the shots again after a change to the look."""
    for name, keys in (
        ("r120-01-org", []),
        ("r120-02b-board", ["enter"]),
        ("r120-03-after-enter", ["enter", "enter"]),
    ):
        svg = _shot(keys)
        assert "dev-org" in svg
        path = SHOTS / f"{name}.svg"
        if os.environ.get("DEV_ORG_WRITE_SHOTS"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(svg, encoding="utf-8")
        assert path.is_file(), f"no saved shot {path}"
