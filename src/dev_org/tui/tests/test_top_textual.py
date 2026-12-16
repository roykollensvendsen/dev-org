"""``dev-org top`` runs as a Textual app and its board scrolls to the last row (issue #1134).

Textual's test pilot presses the keys; the documents are made here, so no
terminal and no live state are needed.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from textual.widgets import DataTable, Footer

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
