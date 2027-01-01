"""The Now tab follows each started issue until it is in main (issue #1824).

The rows come from the core's flow reader on a made-up trace: one issue
tried nine times, others at each step. Pictures at 80 and 120 columns are
saved beside the demo's shots, as the other picture tests do.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from textual.widgets import DataTable, Static

from dev_org.core.observe.flow.flow.issue_flow import FlowBook, FlowReader
from dev_org.entries.tui import command, now_flow
from dev_org.entries.tui.screens import ProjectScreen
from dev_org.entries.tui.tests import shots as picture_folder
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import RED, World

if TYPE_CHECKING:
    from pathlib import Path

    from textual.pilot import Pilot

START = datetime(2026, 12, 19, 0, 0, tzinfo=UTC)
#: The most processor time one key may take (TUI-17).
KEY_LIMIT = 0.1
#: Each key counts its best of this many presses, so a refresh that falls on one press is left out.
ROUNDS = 4


def _at(minute: int) -> str:
    return (START + timedelta(minutes=minute)).isoformat()


def _book() -> FlowBook:
    """Issue #1668 tried nine times; #7 in checks, #8 in the merge queue, #9 in main."""
    book = FlowBook()
    for k in range(9):
        book.add(_rec("loop.picked", 1668, 40 * k, title="The Quality tab shows grades per layer and module"))
        book.add(_rec("delivery.ended", 1668, 40 * k + 30, reason="draft left: out of time"))
    for n, last in ((7, "delivery.waiting_on_ci"), (8, "merge.armed"), (9, "pr.merged")):
        book.add(_rec("loop.picked", n, 300 + n, title=f"Issue {n} takes a long title " * 3))
        book.add(_rec("delivery.ended", n, 310 + n, reason="opened a pull request", pr=str(n * 10)))
        book.add({"event_type": last, "occurred_at": _at(320 + n), "payload": {"pr": str(n * 10)}})
    return book


def _rec(kind: str, n: int, minute: int, **payload: str) -> dict[str, object]:
    return {
        "event_type": kind,
        "task_id": f"t-GH-{n}",
        "occurred_at": _at(minute),
        "payload": {"external_id": str(n), **payload},
    }


def _world(book: FlowBook | None = None) -> World:
    world = World()
    flows = (book or _book()).started(START + timedelta(minutes=360))
    world.flows = tuple(now_flow.row_of(f, UTC) for f in flows)
    return world


def _save(app: DevOrgTop, name: str) -> None:
    """Save the screen as a picture beside the demo's shots (``DEVORG_UPDATE_SHOTS=1``)."""
    app.save_screenshot(f"{name}.svg", path=str(picture_folder.folder()))


def test_now_lists_every_started_issue_with_its_five_marks() -> None:
    world = _world()
    rows = world.flows
    assert [r.issue for r in rows] == [1668, 7, 8, 9]
    first = now_flow.cells(rows[0], 120, 40)
    assert first[1].plain == "  ●  ── ○  ──  ○   ──  ○  ── ○  "
    assert f"{RED_TRY}" in first[2].plain
    assert any(str(span.style) == f"bold {RED}" for span in first[1].spans)
    assert "try" not in now_flow.cells(rows[1], 120, 40)[2].plain
    assert now_flow.marks(rows[3], wide=False).plain == "●─●─●─●─●"


RED_TRY = "try 9"


def test_now_says_it_is_reading_until_the_first_read_has_finished() -> None:
    """An empty list before the first read looked like no issue had started."""
    app = DevOrgTop(World(), refresh=_world)
    app.tick = lambda: None  # type: ignore[method-assign]  # hold the first read back

    async def run() -> tuple[str, str]:
        async with app.run_test(size=(120, 30)) as pilot:
            screen = ProjectScreen("dev-org")
            app.push_screen(screen)
            await pilot.pause(0.3)
            note = app.screen.query_one("#now_more", Static)
            before = str(note.render())
            app.reload()
            screen.refresh_all()
            await pilot.pause()
            return before, str(note.render())

    before, after = asyncio.run(run())
    assert "reading" in before
    assert "4 started" in after


def test_the_title_takes_the_spare_width_also_after_a_resize() -> None:
    app = DevOrgTop(_world())

    async def run() -> tuple[int, int]:
        async with app.run_test(size=(80, 30)) as pilot:
            app.push_screen(ProjectScreen("dev-org"))
            await pilot.pause(0.3)
            table = app.screen.query_one("#now_t", DataTable)
            narrow = table.columns[next(iter(table.columns))].width
            _save(app, "now-flow-80")
            await pilot.resize_terminal(120, 30)
            await pilot.pause(1.3)
            _save(app, "now-flow-120")
            return narrow, table.columns[next(iter(table.columns))].width

    narrow, wide = asyncio.run(run())
    assert wide > narrow
    assert now_flow.columns(160)[0][1] == now_flow.columns(120)[0][1] + 40


def test_enter_opens_the_flow_and_it_follows_the_issue_while_open() -> None:
    world = _world()
    app = DevOrgTop(world)

    async def run() -> tuple[str, str]:
        async with app.run_test(size=(120, 40)) as pilot:
            app.push_screen(ProjectScreen("dev-org"))
            await pilot.pause(0.3)
            await pilot.press("enter")
            await pilot.pause(0.2)
            assert isinstance(app.screen, now_flow.FlowScreen)
            before = str(app.screen.query_one("#flow_s", Static).render())
            book = _book()
            book.add(_rec("loop.picked", 1668, 350))
            app.world.flows = _world(book).flows
            await pilot.pause(1.2)
            after = str(app.screen.query_one("#flow_s", Static).render())
            _save(app, "now-flow-open")
            return before, after

    before, after = asyncio.run(run())
    assert "[ queue ]" in before
    assert "out of time" in before
    assert "\u00d79" in before
    assert "now: waits for a lane" in before
    assert "now: working" in after


@pytest.mark.speed
def test_moving_and_opening_the_flow_cost_at_most_a_tenth_of_a_second() -> None:
    book = _book()
    for n in range(100, 160):
        book.add(_rec("loop.picked", n, 200 + n, title=f"Started issue {n}"))
    app = DevOrgTop(_world(book))

    async def run() -> dict[str, float]:
        took: dict[str, float] = {}
        async with app.run_test(size=(120, 40)) as pilot:
            app.push_screen(ProjectScreen("dev-org"))
            await pilot.pause(0.3)
            for key in ("down", "down", "up", "enter") * ROUNDS:
                cpu = time.process_time()
                await pilot.press(key)
                await pilot.pause()
                spent = time.process_time() - cpu
                took[key] = min(took.get(key, spent), spent)
                if key == "enter":
                    assert isinstance(app.screen, now_flow.FlowScreen)
                    await pilot.press("escape")  # closing redraws the whole project screen; not timed
        return took

    took = asyncio.run(run())
    assert max(took.values()) <= KEY_LIMIT, took


def test_the_live_view_fills_now_from_the_trace_file(tmp_path: Path) -> None:
    """The refresh ``dev-org top`` runs reads each flow from the loop's trace."""
    trace = tmp_path / "follow.jsonl"
    record = _rec("loop.picked", 1824, 0, title="Now follows each started issue")
    trace.write_text(json.dumps(record) + "\n", encoding="utf-8")
    world = command.with_flows(World(), FlowReader(trace), START + timedelta(minutes=5))
    assert [(r.issue, r.step, r.since) for r in world.flows] == [(1824, "work", "00.00")]


def test_an_open_flow_shows_the_third_try_the_loop_writes_to_the_trace(tmp_path: Path) -> None:
    """The whole way: the loop writes a line, the view's own refresh reads it, the open flow shows it."""
    trace = tmp_path / "follow.jsonl"
    records = []
    for k in range(2):
        records.append(_rec("loop.picked", 1824, 40 * k, title="Now follows each started issue"))
        records.append(_rec("delivery.ended", 1824, 40 * k + 30, reason="draft left: out of time"))
    trace.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    reader = FlowReader(trace)
    now = START + timedelta(minutes=90)
    app = DevOrgTop(World(), refresh=lambda: command.with_flows(World(), reader, now))

    async def shown(pilot: Pilot[None], words: str) -> str:
        """The open flow's text once it says ``words``, or as it stands after ten seconds."""
        for _ in range(100):
            text = str(app.screen.query_one("#flow_s", Static).render())
            if words in text:
                break
            await pilot.pause(0.1)
        return text

    async def run() -> tuple[str, bool, str, bool]:
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.3)
            app.push_screen(ProjectScreen("dev-org"))
            await pilot.pause(0.3)
            await pilot.press("enter")
            await pilot.pause()
            assert isinstance(app.screen, now_flow.FlowScreen)
            before, calm = await shown(pilot, "waits for a lane"), app.world.flows[0].bad
            with trace.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(_rec("loop.picked", 1824, 85)) + "\n")
            return before, calm, await shown(pilot, "now: working"), app.world.flows[0].bad

    before, was_red, after, is_red = asyncio.run(run())
    assert "out of time \u00d72" in before
    assert "now: waits for a lane" in before
    assert "now: working" in after
    assert "\u00d73" in after
    assert (was_red, is_red) == (False, True)
