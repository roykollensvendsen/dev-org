"""The Now tab follows each started issue until its work is in main (issue #1824)."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from textual.widgets import DataTable, Static

from dev_org.core.issue_flow import IssueFlows
from dev_org.follow.issue_flows import FlowTail
from dev_org.tui.now_flow import TIMES, FlowScreen, flow_picture
from dev_org.tui.screens import ProjectScreen
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

if TYPE_CHECKING:
    import pathlib

    from dev_org.core.issue_flow import Flow

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
#: TUI-17: moving between rows and opening the flow cost at most this much processor time.
KEY_LIMIT = 0.1
ROUNDS = 5
LIMITS = {"escape": 0.2}


def _rec(kind: str, minutes: float, n: int | None = None, **payload: object) -> dict[str, object]:
    at = (NOW - timedelta(hours=6) + timedelta(minutes=minutes)).isoformat()
    task = f"t-GH-{n}" if n else ""
    return {"event_type": kind, "task_id": task, "occurred_at": at, "payload": payload}


def _records(count: int = 3) -> list[dict[str, object]]:
    title = "The Quality tab shows grades per layer and module"
    records = []
    for k in range(4):  # issue #1668 went round four times
        records.append(_rec("loop.picked", k * 40, 1668, title=title))
        records.append(_rec("delivery.ended", k * 40 + 30, 1668, reason="a draft", pr="9", draft=True))
    picked = (
        _rec("loop.picked", 10, n, title=f"Issue {n} with a rather long title to cut")
        for n in range(2000, 2000 + count)
    )
    return [*records, *picked]


def _flows(records: list[dict[str, object]] | None = None) -> list[Flow]:
    return IssueFlows().add_all(records or _records()).started(NOW)


def _world(flows: list[Flow]) -> World:
    world = World()
    world.real = True
    world.flows = flows
    return world


def _lines(table: DataTable[object]) -> list[str]:
    return [table.render_line(y).text for y in range(table.size.height)]


def test_now_lists_every_started_issue_with_five_marks_red_after_three_tries() -> None:
    world = _world(_flows())

    async def run(width: int) -> list[str]:
        app = DevOrgTop(world, refresh=lambda: world)
        async with app.run_test(size=(width, 30)) as pilot:
            app.push_screen(ProjectScreen("dev-org"))
            await pilot.pause(0.2)
            return _lines(app.screen.query_one("#now_t", DataTable))

    wide = asyncio.run(run(120))
    text = "\n".join(wide)
    assert "queue  work  checks  merge  main" in text
    rows = [line for line in wide if "#" in line]
    assert len(rows) == 4, wide
    assert any("#1668" in line and "try 4" in line for line in rows), rows
    assert all("●" in line and "○" in line for line in rows), rows
    narrow = asyncio.run(run(80))
    assert len([line for line in narrow if "#" in line]) == 4, narrow


def test_the_title_takes_the_spare_width_also_after_a_resize() -> None:
    world = _world(_flows())
    app = DevOrgTop(world, refresh=lambda: world)

    async def run() -> tuple[int, int]:
        async with app.run_test(size=(80, 30)) as pilot:
            app.push_screen(ProjectScreen("dev-org"))
            await pilot.pause(0.2)
            table = app.screen.query_one("#now_t", DataTable)
            before = table.columns[next(iter(table.columns))].width
            await pilot.resize_terminal(140, 30)
            await pilot.pause(0.3)  # the screen draws itself again at the new width
            return before, table.columns[next(iter(table.columns))].width

    before, after = asyncio.run(run())
    assert after >= before + 20, (before, after)


def test_enter_opens_the_flow_with_its_arrow_back_and_it_follows_the_issue() -> None:
    flows = _flows()
    world = _world(flows)
    app = DevOrgTop(world, refresh=lambda: world)

    async def run() -> tuple[str, str]:
        async with app.run_test(size=(120, 35)) as pilot:
            app.push_screen(ProjectScreen("dev-org"))
            await pilot.pause(0.2)
            table = app.screen.query_one("#now_t", DataTable)
            table.move_cursor(row=[f.issue for f in flows].index(1668))
            await pilot.press("enter")
            await pilot.pause(0.2)
            assert isinstance(app.screen, FlowScreen)
            first = str(app.screen.query_one("#flow_pic", Static).render())
            # A lane picks the issue again: the open flow shows it at its next draw.
            world.flows = _flows([*_records(), _rec("loop.picked", 300, 1668)])
            app.screen.redraw()
            await pilot.pause(0.1)
            return first, str(app.screen.query_one("#flow_pic", Static).render())

    first, after = asyncio.run(run())
    assert f"out of time {TIMES}4" in first
    assert f"{TIMES}5" in first  # queue: the first arrival and four moves back
    assert "now: waits for a lane" in first
    assert "now: working" in after


def test_a_flow_is_drawn_with_its_moves_back() -> None:
    flow = next(f for f in _flows() if f.issue == 1668)
    picture = flow_picture(flow).plain
    assert "[ queue ]" in picture
    assert "▲" in picture
    assert "└" in picture


def test_the_tail_reads_only_what_was_added_and_github_merges(tmp_path: pathlib.Path) -> None:
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(r) + "\n" for r in _records(1)))
    merged: list[dict[str, object]] = []
    tail = FlowTail(trace, merged=lambda: merged)
    tail.started(NOW)
    assert tail.first is not None
    tail.first.join(5)
    assert {f.issue for f in tail.started(NOW)} == {1668, 2000}
    with trace.open("a") as handle:
        handle.write(
            json.dumps(_rec("delivery.ended", 40, 2000, reason="opened a pull request", pr="77")) + "\n"
        )
        handle.write('{"event_type": "loop.picked", "half a line')
    merged.append({"number": 77, "mergedAt": (NOW - timedelta(minutes=5)).isoformat().replace("+00:00", "Z")})
    flows = {f.issue: f for f in tail.started(NOW)}
    assert flows[2000].step == "main"


def test_moving_between_rows_and_opening_the_flow_costs_at_most_a_tenth_of_a_second() -> None:
    world = _world(_flows(_records(200)))

    async def run() -> dict[str, float]:
        app = DevOrgTop(world, refresh=lambda: world)
        took: dict[str, float] = {}
        async with app.run_test(size=(120, 40)) as pilot:
            app.push_screen(ProjectScreen("dev-org"))
            await pilot.pause(0.3)
            for key in ("down", "down", "up", "enter", "escape", "enter"):
                cpu = time.process_time()
                await pilot.press(key)
                await pilot.pause()
                took[key] = max(took.get(key, 0.0), time.process_time() - cpu)
        return took

    best: dict[str, float] = {}
    for _ in range(ROUNDS):
        took = asyncio.run(run())
        best = {k: min(t, best.get(k, t)) for k, t in took.items()}
        if all(t <= LIMITS.get(k, KEY_LIMIT) for k, t in best.items()):
            break
    # Closing redraws every tab of the project screen, as after any window; it keeps the view's 0.2 s.
    slow = {k: t for k, t in best.items() if t > LIMITS.get(k, KEY_LIMIT)}
    assert not slow, best
