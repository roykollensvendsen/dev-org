"""Needs you lists each open stall the stall watch names (issue #1658, epic #1605).

``dev-org needs`` printed the open stalls, but the terminal view's Needs you
did not, so the owner saw a stall only by running a command. These tests let
the real stall watch open three stalls and close one with ``flow.unstalled``,
then draw the view as its refresh builds it.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from textual.widgets import DataTable, Static

from dev_org.core.observe.watch import stall_memory
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.entries.tui import command
from dev_org.entries.tui.top import DevOrgTop
from dev_org.service.journal.follow import needs

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.entries.tui.world import World

START = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
GREEN = stall_watch.Broken(stall_memory.GREEN_NOT_ARMED, "PR #1701")
RED = stall_watch.Broken(stall_memory.RED_NOT_HANDED_BACK, "PR #1702")
LANE = stall_watch.Broken(stall_memory.LANE_ON_CLOSED, "issue #1703")


def _open_three_then_close_one(path: Path) -> tuple[datetime, list[tuple[str, dict[str, object]]]]:
    """Three stalls open; a later pass sees the red PR handed back, which closes its stall."""
    events: list[tuple[str, dict[str, object]]] = []

    def record(event: str, payload: dict[str, object]) -> None:
        events.append((event, payload))

    stall_watch.tend([GREEN, RED, LANE], START, "test", record, path)
    later = START + timedelta(minutes=25)
    stall_watch.tend([GREEN, RED, LANE], later, "test", record, path)
    closed = START + timedelta(minutes=40)
    stall_watch.tend([GREEN, LANE], closed, "test", record, path)
    return closed + timedelta(minutes=5), events


def _cells(table: DataTable[Any]) -> list[str]:
    return [str(cell) for row in range(table.row_count) for cell in table.get_row_at(row)]


def _needs_rows(world: World) -> list[str]:
    app = DevOrgTop(world, refresh=lambda: world)

    async def walk() -> list[str]:
        async with app.run_test(size=(140, 40)) as pilot:
            app.speed = 0
            await pilot.pause()
            app.action_go("needs")
            await pilot.pause()
            assert app.screen.query_one("#no-needs", Static).display is False
            return _cells(app.screen.query_one("#nd", DataTable))

    return asyncio.run(walk())


def test_two_open_stalls_show_and_the_closed_one_has_left(tmp_path: Path) -> None:
    path = tmp_path / "stall-watch.json"
    now, events = _open_three_then_close_one(path)
    assert ("flow.unstalled", {"rule": RED.rule, "subject": "PR #1702"}) in events
    world = command.live(
        lambda _now: {"records": []}, now=now, stalls=lambda at: needs.read_open_stalls(at, path)
    )
    rows = _needs_rows(world)
    assert "PR #1701" in rows
    assert "stalled: green but not set to merge" in rows
    assert "45m" in rows
    assert "issue #1703" in rows
    assert "stalled: a lane still runs for a closed issue" in rows
    assert not any("1702" in cell for cell in rows)
    assert not any("handed back" in cell for cell in rows)


def test_an_unchanged_green_draft_is_named_in_plain_words(tmp_path: Path) -> None:
    path = tmp_path / "stall-watch.json"
    draft = stall_watch.Broken("green-draft-unchanged", "PR #1599")
    stall_watch.tend([draft], START, "test", lambda *_: None, path)
    now = START + timedelta(minutes=25)
    world = command.live(
        lambda _now: {"records": []}, now=now, stalls=lambda at: needs.read_open_stalls(at, path)
    )
    rows = _needs_rows(world)
    assert "stalled: a green draft nobody has moved on" in rows
    assert "PR #1599" in rows
    assert "25m" in rows


@pytest.mark.speed
def test_a_refresh_after_unstalled_drops_the_row_within_a_fifth_of_a_second(tmp_path: Path) -> None:
    path = tmp_path / "stall-watch.json"
    stall_watch.tend([GREEN, RED], START, "test", lambda *_: None, path)
    stall_watch.tend([GREEN, RED], START + timedelta(minutes=30), "test", lambda *_: None, path)
    now = START + timedelta(minutes=32)

    def refresh() -> World:
        return command.live(
            lambda _now: {"records": []}, now=now, stalls=lambda at: needs.read_open_stalls(at, path)
        )

    assert {row[1] for row in refresh().needs} == {"PR #1701", "PR #1702"}
    stall_watch.tend([GREEN], START + timedelta(minutes=31), "test", lambda *_: None, path)
    began = time.perf_counter()
    after = refresh()
    assert time.perf_counter() - began < 0.2
    assert [row[1] for row in after.needs] == ["PR #1701"]


def _rules_without_words(words: dict[str, str]) -> list[str]:
    """Each rule the stall watch can open that ``words`` does not explain."""
    return sorted({*stall_watch.LIMITS, stall_memory.SKIPPED_AGAIN} - set(words))


def test_every_stall_rule_has_plain_words(monkeypatch: pytest.MonkeyPatch) -> None:
    missing = _rules_without_words(needs.STALL_WHY)
    assert not missing, f"add plain words to STALL_WHY in follow/needs.py for: {', '.join(missing)}"
    monkeypatch.setitem(stall_watch.LIMITS, "a-new-rule", timedelta(0))
    assert _rules_without_words(needs.STALL_WHY) == ["a-new-rule"]


def test_every_rule_reads_in_plain_words_and_an_issue_links_to_its_page() -> None:
    assert set(needs.STALL_WHY) == {*stall_watch.LIMITS, stall_memory.SKIPPED_AGAIN}
    row = needs.stall_rows([{"rule": "new-rule", "subject": "PR #5", "age_minutes": 3}], project="dev-org")
    assert row == [("dev-org", "PR #5", "stalled: new-rule", 3)]
    assert needs.page_url("issue #1703", "o/r") == "https://github.com/o/r/issues/1703"
    assert needs.page_url("PR #1701", "o/r") == "https://github.com/o/r/pull/1701"
