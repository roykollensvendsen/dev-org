"""dev-org top fills the demo's screens from a recorded trace, and its numbers agree (issue #1239).

The first attempts showed "0 merged today" while many pull requests had merged
and lanes "0/?" while two ran. Each figure is checked here against the source
dev-org's own commands count it from: ``flow --hourly``'s buckets, the open
deliveries, and the loop's latest ``loop.skipped`` events.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from textual.widgets import DataTable, Static, TabbedContent

from dev_org.core.observe.flow.flow import hourly as flow_hourly
from dev_org.core.observe.flow.flow import issue_flow
from dev_org.entries.tui import board_order, command, model, now_flow
from dev_org.entries.tui.screens import ProjectScreen
from dev_org.entries.tui.tests import shots as picture_folder
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.widgets import Base
from dev_org.entries.tui.world import World

if TYPE_CHECKING:
    import pathlib

    import pytest

NOW = datetime(2026, 12, 16, 14, 0, tzinfo=UTC)
#: The owner's zone; the saved shots are drawn in it, as the owner reads them (issue #1338).
OSLO = ZoneInfo("Europe/Oslo")
SHOTS = picture_folder.COMMITTED
# The saved shots change on every run (Textual hashes its style names), so a
# plain test run leaves them alone; set DEVORG_UPDATE_SHOTS=1 to write them again.
SAVE_SHOTS = picture_folder.updating()


def _at(minutes_ago: int) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).isoformat()


def _trace() -> list[dict[str, object]]:
    """A recorded day: merges today and yesterday, two open lanes, one ended, three skips."""
    records: list[dict[str, object]] = [
        {"event_type": "pr.merged", "occurred_at": _at(5 + n * 9), "payload": {"pr": 2000 + n}}
        for n in range(80)
    ]
    records.append({"event_type": "pr.merged", "occurred_at": _at(60 * 20), "payload": {"pr": 1}})
    started = [
        ("GH-1239", "dev-org top fills the demo's screens"),
        ("GH-1240", "Cost per phase"),
        ("GH-1241", "Ended"),
    ]
    for ext, title in started:
        records.append(
            {
                "event_type": "delivery.started",
                "occurred_at": _at(30),
                "payload": {"external_id": ext, "title": title},
            }
        )
    records.append(
        {"event_type": "delivery.ended", "occurred_at": _at(10), "payload": {"external_id": "GH-1241"}}
    )
    skips = [
        ("GH-900", "Old title", "not labelled ready", "P1"),
        ("GH-901", "Split me", "must be split first", "P2"),
        ("GH-900", "Index the board", "waits for another issue", "P1"),
    ]
    for ext, title, reason, prio in skips:
        payload = {"external_id": ext, "title": title, "reason": reason, "priority": prio}
        records.append({"event_type": "loop.skipped", "occurred_at": _at(3), "payload": payload})
    return records


def test_merged_today_matches_flow_hourly() -> None:
    records = _trace()
    world = model.real_world(records, now=NOW, lanes=2, zone=UTC)
    midnight = NOW.replace(hour=0, minute=0)
    rows = flow_hourly.buckets(records, since=midnight, now=NOW, width=timedelta(hours=1), zone=UTC)
    assert world.hubs[0].merged == sum(row.merged for row in rows) > 0


def test_lanes_match_the_running_deliveries() -> None:
    world = model.real_world(_trace(), now=NOW, lanes=2, zone=UTC)
    assert sorted(s.issue for s in world.sessions) == [1239, 1240]
    assert world.machines[0].busy == 2
    assert world.hubs[0].lanes == 2


def test_board_follows_the_latest_skips() -> None:
    world = model.real_world(_trace(), now=NOW, lanes=2, zone=UTC)
    waiting = [i for i in world.issues if i.state == "waiting"]
    assert [(i.n, i.title, i.why, i.prio) for i in waiting] == [
        (901, "Split me", "must be split first", 2),
        (900, "Index the board", "waits for another issue", 1),
    ]
    assert set(world.held()) == {"must be split first", "waits for another issue"}


def test_board_lists_the_ready_issues_first_and_numbers_only_them() -> None:
    # Issue #1388: "next 1" must be the issue the loop picks next, not an old epic.
    skips = [
        _skip(5, "GH-198", "it is an epic, not a delivery"),
        _skip(5, "GH-272", "it is not labelled ready"),
        _skip(5, "GH-1300", "a live session holds it: lane-b"),
        _skip(5, "GH-1351", "the model engine 'claude' is still down"),
        _skip(5, "GH-1340", "the model engine 'claude' is still down"),
    ]
    world = model.real_world(skips, now=NOW, lanes=2, zone=UTC)
    rows = [(k, i.n, board_order.group(i)) for k, i in board_order.ordered(world.issues)]
    assert rows == [
        (1, 1340, "ready"),
        (2, 1351, "ready"),
        (None, 1300, "held"),
        (None, 198, "not ready"),
        (None, 272, "not ready"),
    ]


#: The sections whose shots are saved for review; a plain run draws only the first.
SECTIONS = ("org", "needs", "follow", "places", "moves")


def test_the_screens_draw_the_real_world_and_save_shots() -> None:
    # The loop skips the same issue on every look; the shots show it once (issue #1338).
    repeats = [_skip(minute, "GH-901", "must be split first") for minute in range(9, 3, -1)]
    world = model.real_world([*_trace(), *repeats], now=NOW, lanes=2, zone=OSLO)
    assert world.places == {}
    assert world.moves == []
    app = DevOrgTop(world, refresh=lambda: world)

    async def shoot() -> list[str]:
        texts = []
        async with app.run_test(size=(120, 40)) as pilot:
            app.speed = 0
            for section in SECTIONS if SAVE_SHOTS else SECTIONS[:1]:
                app.action_go(section)
                await pilot.pause()
                svg = app.export_screenshot(title=f"dev-org top: live {section}")
                if SAVE_SHOTS:
                    (picture_folder.folder() / f"live-{section}.svg").write_text(svg)
                texts.append(svg)
        return texts

    texts = asyncio.run(shoot())
    assert "dev-org" in texts[0]
    for section in SECTIONS:
        assert (SHOTS / f"live-{section}.svg").is_file(), f"the {section} shot is saved for review"


def test_dev_org_top_reads_the_loops_trace_file(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The lanes come from the settings; pin them so this machine's own do not count.
    monkeypatch.setattr(command, "_configured_lanes", lambda: 1)
    trace = tmp_path / "follow.jsonl"
    lines = [json.dumps(record) for record in _trace()]
    trace.write_text("\n".join([*lines, "not json"]) + "\n", encoding="utf-8")
    world = command.live_world(trace, now=NOW)
    assert sorted(s.issue for s in world.sessions) == [1239, 1240]
    assert world.hubs[0].lanes == 2
    assert {i.n for i in world.issues if i.state == "waiting"} == {900, 901}


def test_the_real_view_reads_again_instead_of_making_up_moves() -> None:
    first = model.real_world(_trace(), now=NOW, lanes=2, zone=UTC)
    second = model.real_world(_trace()[:3], now=NOW, lanes=0, zone=UTC)
    app = DevOrgTop(first, refresh=lambda: second)
    app.reload()
    assert app.world is second
    assert second.moves == []
    assert [e[4] for e in second.events] == ["merged: PR #2002", "merged: PR #2001", "merged: PR #2000"]


def test_follow_and_org_events_come_from_the_trace() -> None:
    records: list[dict[str, object]] = [
        *_trace(),
        {"event_type": "work.edited", "occurred_at": _at(2), "payload": {"external_id": "GH-1239"}},
        {"event_type": "work.committed", "occurred_at": _at(1), "task_id": "t-GH-1239", "payload": {}},
        {"event_type": "pr.opened", "occurred_at": _at(1), "external_id": "GH-1239", "payload": {"pr": "12"}},
        {"event_type": "loop.engine_chosen", "occurred_at": _at(1), "payload": {}},
    ]
    world = model.real_world(records, now=NOW, lanes=2, zone=UTC)
    whats = [e[4] for e in world.events]
    assert len(whats) == len(records) - 1, "every shown event is listed, the unknown one left out"
    assert sum(w.startswith("merged") for w in whats) == 81
    assert whats[-3:] == ["changed a file", "committed", "opened a PR: #12"]
    assert [e[2].plain for e in world.events[-3:]] == ["dev-org#1239"] * 3
    assert world.events[-1][0] == "13:59"
    app = DevOrgTop(world, refresh=lambda: world)

    async def screens() -> tuple[str, str]:
        async with app.run_test(size=(120, 40)) as pilot:
            app.speed = 0
            app.action_go("follow")
            await pilot.pause()
            follow = app.export_screenshot()
            app.action_go("org")
            await pilot.pause()
            return follow, app.export_screenshot()

    follow, org = asyncio.run(screens())
    assert "opened" in follow
    assert "opened" in org


def _shown_times(text: str) -> list[str]:
    return re.findall(r"^(\d\d:\d\d) ", text, flags=re.MULTILINE)


def test_follow_and_org_events_read_in_time_order_though_recorded_out_of_order() -> None:
    """Rows recorded grouped by kind still read oldest first on both screens (issue #1331)."""
    records: list[dict[str, object]] = [
        {"event_type": "pr.opened", "occurred_at": _at(3), "external_id": "GH-7", "payload": {"pr": 7}},
        {"event_type": "pr.merged", "occurred_at": _at(5), "payload": {"pr": 1}},
        {"event_type": "pr.merged", "occurred_at": _at(30), "payload": {"pr": 2}},
        {"event_type": "pr.merged", "occurred_at": _at(40), "payload": {"pr": 3}},
        {"event_type": "work.committed", "occurred_at": _at(10), "task_id": "t-GH-7", "payload": {}},
        {"event_type": "delivery.started", "occurred_at": _at(50), "payload": {"external_id": "GH-7"}},
        {"event_type": "work.edited", "occurred_at": _at(1), "payload": {"external_id": "GH-7"}},
    ]
    world = model.real_world(records, now=NOW, lanes=1, zone=UTC)
    times = [e[0] for e in world.events]
    assert times == sorted(times)
    assert times[0] == "13:10"
    app = DevOrgTop(world, refresh=lambda: world)

    async def screens() -> tuple[str, str]:
        async with app.run_test(size=(120, 40)) as pilot:
            app.speed = 0
            app.action_go("follow")
            await pilot.pause()
            follow = str(app.screen.query_one("#flog", Static).content)
            app.action_go("org")
            await pilot.pause()
            return follow, str(app.screen.query_one("#events", Static).content)

    follow, org = asyncio.run(screens())
    for shown in (_shown_times(follow), _shown_times(org)):
        assert len(shown) >= 4
        assert shown == sorted(shown), "the shown times never go down"
    # The merges at 13:20 and 13:30 fold into one row placed at the newer one.
    assert "13:30" in follow
    assert "13:20" not in follow
    assert "\N{MULTIPLICATION SIGN}2" in follow


def test_enter_on_the_real_org_screen_opens_the_project() -> None:
    """Enter on the hub row opens its project even though real data names no places."""
    world = model.real_world(_trace(), now=NOW, lanes=2)
    app = DevOrgTop(world, refresh=lambda: world)

    async def press_enter() -> str:
        # Wait for the screen to change rather than a fixed pause: beside the
        # loaded full suite 0.2 s was not always enough for the push to land.
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.2)
            await pilot.press("enter")
            for _ in range(100):
                if type(app.screen).__name__ == "ProjectScreen":
                    break
                await pilot.pause(0.05)
            return type(app.screen).__name__

    assert asyncio.run(press_enter()) == "ProjectScreen"


#: The project screen's tabs in the order Tab walks them.
PROJECT_TABS = ("now", "board", "flow", "history", "stats", "quality", "upkeep", "where", "settings")


def test_enter_on_every_project_tab_of_the_real_view_opens_without_a_crash() -> None:
    """Enter on the first row of each project tab works with real data (owner, 17 December).

    Flow opened a held list that asked real issues how long they were held, and
    Where opened a place the real data does not name; both crashed the view.
    """
    world = model.real_world(_trace(), now=NOW, lanes=2)

    async def enter_on_each_tab() -> dict[str, str]:
        # As `dev-org top` runs it: real data is read again, never simulated forward.
        # One project screen serves every tab: after each Enter the view goes back
        # to it and Tab moves on, rather than a new view per tab (issue #6918).
        app = DevOrgTop(world, refresh=lambda: world)
        opened: dict[str, str] = {}
        async with app.run_test(size=(170, 45)) as pilot:
            await pilot.pause(0.2)
            await pilot.press("enter")
            await pilot.pause()
            project = app.screen
            tabs = project.query_one("#tabs", TabbedContent)
            for step in range(len(PROJECT_TABS)):
                if step:
                    await pilot.press("tab")
                    await pilot.pause()
                active = str(tabs.active)
                await pilot.press("enter")
                await pilot.pause()
                opened[active] = type(app.screen).__name__
                while app.screen is not project:
                    app.pop_screen()
                await pilot.pause()
        return opened

    opened = asyncio.run(enter_on_each_tab())
    assert list(opened) == list(PROJECT_TABS)
    assert opened["flow"] == "HeldScreen"
    assert opened["where"] == "MachinesScreen"


def test_every_time_is_shown_in_the_local_zone_header_clock_included() -> None:
    """A trace written in UTC reads in Oslo time on an Oslo machine (issue #1338)."""
    records: list[dict[str, object]] = [
        {"event_type": "pr.opened", "occurred_at": _at(50), "external_id": "GH-7", "payload": {"pr": 7}},
        {"event_type": "pr.merged", "occurred_at": _at(10), "payload": {"pr": 7}},
    ]
    world = model.real_world(records, now=NOW, lanes=1, zone=OSLO)
    assert world.now() == "15:00", "the header clock is 14:00 UTC in Oslo"
    assert [e[0] for e in world.events] == ["14:10", "14:50"]
    app = DevOrgTop(world)

    async def header() -> str:
        async with app.run_test(size=(120, 40)) as pilot:
            app.speed = 0
            app.action_go("follow")
            await pilot.pause()
            return app.export_screenshot()

    shot = asyncio.run(header())
    assert "15:00" in shot
    assert "14:50" in shot


def test_the_machines_own_zone_is_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    time.tzset()
    try:
        world = model.real_world(_trace(), now=NOW, lanes=2)
    finally:
        monkeypatch.undo()
        time.tzset()
    assert world.now() == "23:00", "14:00 UTC is 23:00 in Tokyo"
    assert world.events[-1][0] == "22:57"


def _skip(minutes_ago: int, issue: str, reason: str) -> dict[str, object]:
    payload = {"external_id": issue, "title": "t", "reason": reason}
    return {"event_type": "loop.skipped", "occurred_at": _at(minutes_ago), "payload": payload}


def test_repeated_skips_fold_into_one_row_until_the_reason_changes() -> None:
    """Forty skips a minute leave the work rows on screen (issue #1338)."""
    records: list[dict[str, object]] = [
        {"event_type": "delivery.started", "occurred_at": _at(20), "payload": {"external_id": "GH-7"}},
        {"event_type": "work.committed", "occurred_at": _at(12), "task_id": "t-GH-7", "payload": {}},
        {"event_type": "pr.opened", "occurred_at": _at(2), "external_id": "GH-7", "payload": {"pr": 7}},
    ]
    records.extend(
        _skip(minute, f"GH-{100 + n}", "not labelled ready") for minute in range(19, 0, -1) for n in range(40)
    )
    records.append(_skip(1, "GH-100", "waits for another issue"))
    world = model.real_world(records, now=NOW, lanes=1, zone=UTC)
    skips = [e for e in world.events if e[4].startswith("not picked")]
    assert len(skips) == 41, "one row per issue, and one more where a reason changed"
    assert skips[-1][4] == "not picked: waits for another issue"
    whats = [e[4] for e in world.events]
    assert {"started", "committed", "opened a PR: #7"} <= set(whats)
    app = DevOrgTop(world)

    async def screens() -> tuple[str, str]:
        async with app.run_test(size=(120, 40)) as pilot:
            app.speed = 0
            app.action_go("follow")
            await pilot.pause()
            follow = str(app.screen.query_one("#flog", Static).content)
            app.action_go("org")
            await pilot.pause()
            return follow, str(app.screen.query_one("#events", Static).content)

    follow, org = asyncio.run(screens())
    for shown in (follow, org):
        assert "opened a PR" in shown


def test_a_timer_tick_before_the_speed_is_set_does_not_crash_a_real_world() -> None:
    """The refresh timer once ran the demo on real data and raised on an empty max()."""
    world = model.real_world([], now=NOW, lanes=1, zone=UTC)
    app = DevOrgTop(world)
    before = list(world.events)
    app.tick()
    assert world.events == before, "real data is never simulated forward"


def _live_pick() -> list[dict[str, object]]:
    """A pick as the loop writes it to its trace, then the engine it chose (issue #1387)."""
    payload = {"external_id": "1376", "title": "The merge pass", "attempt": 1, "lane": "a"}
    chosen = {"external_id": "1376", "title": "The merge pass", "engine": "claude-code", "why": "configured"}
    return [
        {"event_type": "loop.picked", "occurred_at": _at(18), "payload": payload},
        {"event_type": "loop.engine_chosen", "occurred_at": _at(18), "payload": chosen},
    ]


def test_a_running_deliverys_time_counts_from_its_pick() -> None:
    world = model.real_world(_live_pick(), now=NOW, lanes=2, zone=UTC)
    assert [(s.issue, int(s.minutes)) for s in world.sessions] == [(1376, 18)]


def test_the_engine_column_names_the_engine_the_loop_chose() -> None:
    world = model.real_world(_live_pick(), now=NOW, lanes=2, zone=UTC)
    assert [s.engine for s in world.sessions] == ["claude-code"]


def test_number_and_title_keep_their_space_in_every_now_row() -> None:
    """Rows that are not selected drew "#1376The merge pass" (issue #1387)."""
    records = [*_live_pick(), *_trace()]
    world = model.real_world(records, now=NOW, lanes=2, zone=UTC)
    # The Now tab lists each started issue from the core's flow reader (issue #1824).
    book = issue_flow.FlowBook()
    for record in records:
        book.add(record)
    world.flows = tuple(now_flow.row_of(f, UTC) for f in book.started(NOW))
    app = DevOrgTop(world, refresh=lambda: world)

    async def now_tab() -> tuple[list[str], list[list[str]]]:
        async with app.run_test(size=(120, 35)) as pilot:
            app.push_screen(ProjectScreen("dev-org"))
            await pilot.pause(0.2)
            strips = [app.screen.query_one("#now_t", DataTable).render_line(y) for y in range(1, 5)]
            return [strip.text for strip in strips], [[seg.text for seg in strip] for strip in strips]

    lines, pieces = asyncio.run(now_tab())
    # A piece that opens with the space is where a drawn picture lost it; the number keeps it.
    assert not [text for row in pieces for text in row if re.search(r"#\d+$", text)]
    rows = [line for line in lines if "#" in line]
    assert rows, lines
    for line in rows:
        assert re.search(r"#\d+ ", line), line


def test_the_real_view_is_not_titled_a_demo() -> None:
    real = DevOrgTop(model.real_world(_trace(), now=NOW, lanes=2, zone=UTC))
    assert real.title == "dev-org top"
    assert "(demo)" in DevOrgTop(World()).title


def _empty_line(section: str, line_id: str) -> tuple[bool, str]:
    """Draw one section of a world with nothing in it, and read the line that says why."""
    world = model.real_world(_trace(), now=NOW, lanes=2, zone=UTC)
    world.needs.clear()
    app = DevOrgTop(world, refresh=lambda: world)

    async def draw() -> tuple[bool, str]:
        async with app.run_test(size=(120, 40)) as pilot:
            app.speed = 0
            app.action_go(section)
            # Until the first read has finished the screen says it is reading (issue #1566).
            for _ in range(100):
                await pilot.pause(0.05)
                if app.read_done:
                    break
            screen = app.screen
            assert isinstance(screen, Base)
            screen.update_body(120)
            await pilot.pause()
            line = app.screen.query_one(line_id, Static)
            return line.display, str(line.content)

    return asyncio.run(draw())


def test_an_empty_needs_you_screen_says_nothing_waits_for_you() -> None:
    """Empty, the screen reads as empty, not as loading or broken (issue #1386)."""
    shown, line = _empty_line("needs", "#no-needs")
    assert shown
    assert "Nothing waits for you" in line


def test_an_empty_places_table_says_no_place_is_known_and_how_one_comes() -> None:
    """Both the org screen and the places screen name the command (issue #1386)."""
    for section in ("org", "places"):
        shown, line = _empty_line(section, "#no-places")
        assert shown, f"the {section} screen shows its empty line"
        assert "No place is known" in line
        assert "dev-org work --node" in line
