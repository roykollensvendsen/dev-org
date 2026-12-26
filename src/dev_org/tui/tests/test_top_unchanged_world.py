"""The open view neither builds its world nor draws its screen again while nothing changed (issue #4455)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from textual.widgets import Static

from dev_org.follow import trace_tail
from dev_org.tui import command, project_parts, real_world, unchanged
from dev_org.tui.top import DevOrgTop
from dev_org.tui.widgets import Base

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from dev_org.tui.world import World

START = datetime(2026, 12, 25, 22, 0, tzinfo=UTC)
Rows = list[dict[str, object]]


class Clock:
    def __init__(self) -> None:
        self.at = START

    def __call__(self) -> datetime:
        return self.at


class Source:
    """What the view reads, and a build that costs a second of processor time."""

    def __init__(self) -> None:
        self.records: Rows = [_event("loop.picked", 1)]
        self.stalls: Rows = []
        self.clock = Clock()
        self.spent = 0.0
        self.refresh = unchanged.ReusedWorld(
            read=lambda _moment: {"records": list(self.records)},
            build=self.build,
            stalls=lambda _moment: self.stalls,
            clock=self.clock,
            spent=lambda: self.spent,
        )

    def build(self, follow: dict[str, object], now: datetime, held: Rows, stalls: Rows) -> World:
        self.spent += 1.0
        return command.world_from(follow, now, held, stalls)

    def after(self, seconds: float) -> World:
        self.clock.at += timedelta(seconds=seconds)
        return self.refresh()


def _event(kind: str, issue: int, reason: str = "", **more: object) -> dict[str, object]:
    payload = {"external_id": f"GH-{issue}", "title": f"Issue {issue}", "reason": reason}
    return {"event_type": kind, "occurred_at": START.isoformat(), "payload": payload, **more}


def test_an_unchanged_trace_is_not_built_again() -> None:
    source = Source()
    first = source.refresh()
    assert source.after(60) is first
    assert source.refresh.builds == 1


def test_the_clock_moves_on_without_a_build() -> None:
    source = Source()
    before = source.refresh().clock
    assert source.after(60).clock == before + 1
    assert source.refresh.builds == 1


def test_a_stall_that_only_grew_older_builds_nothing() -> None:
    source = Source()
    source.stalls = [{"rule": "conflict-left", "subject": "PR #1", "age_minutes": 3}]
    source.refresh()
    source.stalls = [{"rule": "conflict-left", "subject": "PR #1", "age_minutes": 4}]
    source.after(2)
    assert source.refresh.builds == 1


def test_a_new_stall_is_shown_at_the_next_read() -> None:
    source = Source()
    source.refresh()
    source.stalls = [{"rule": "conflict-left", "subject": "PR #1", "age_minutes": 3}]
    assert any("PR #1" in str(row) for row in source.after(2).needs)


def test_new_records_wait_until_the_last_build_is_paid_for() -> None:
    source = Source()
    source.refresh()
    source.records.append(_event("loop.picked", 2))
    source.after(unchanged.PACE - 1)
    assert source.refresh.builds == 1
    assert len(source.after(1).sessions) == 2


def test_an_old_build_is_made_again_so_its_ages_move_on() -> None:
    source = Source()
    first = source.refresh()
    assert source.after(unchanged.REBUILD_AFTER.total_seconds()) is not first


def test_an_open_screen_with_nothing_changed_draws_no_text_again(monkeypatch: pytest.MonkeyPatch) -> None:
    world = Source().refresh()
    drawn: list[str | None] = []
    real = Static.update

    def update(self: Static, *args: object, **kwargs: object) -> None:
        drawn.append(self.id)
        real(self, *args, **kwargs)  # type: ignore[arg-type]

    async def redraws(key: str) -> list[str | None]:
        app = DevOrgTop(world, refresh=lambda: world)
        async with app.run_test(size=(170, 45)) as pilot:
            await pilot.press(key)
            await pilot.pause()
            screen = app.screen
            assert isinstance(screen, Base)
            screen.refresh_all()
            drawn.clear()
            screen.refresh_all()
            unchanged_draw = list(drawn)
            world.clock += 1
            screen.refresh_all()
            assert drawn == ["top"], "only the line with the clock is drawn when the minute turns"
            return unchanged_draw

    monkeypatch.setattr(Static, "update", update)
    for key in ("1", "enter", "2", "3", "4", "5", "6"):
        assert asyncio.run(redraws(key)) == [], f"after {key}"


def test_a_repeated_skip_changes_nothing_in_the_world() -> None:
    skips = [("a", 1), ("b", 2), ("a", 1), ("c", 1), ("b", 2), ("c", 1), ("b", 3), ("b", 2)]
    records = [_event("loop.skipped", issue, reason) for reason, issue in skips]
    told = real_world.without_repeats(records)
    assert len(told) < len(records)
    assert list(real_world.skipped(told).items()) == list(real_world.skipped(records).items())
    full, short = (real_world.build(rows, now=START, lanes=1) for rows in (records, told))
    assert short.events == full.events


def test_the_board_builds_its_rows_once_for_each_world(monkeypatch: pytest.MonkeyPatch) -> None:
    source = Source()
    built: list[World] = []
    real = project_parts.board_rows

    def rows(world: World, project: str) -> project_parts.Rows:
        built.append(world)
        return real(world, project)

    async def second_world() -> None:
        app = DevOrgTop(source.refresh(), refresh=source.refresh)
        async with app.run_test(size=(170, 45)) as pilot:
            await pilot.press("enter")
            await pilot.pause()
            screen = app.screen
            assert isinstance(screen, Base)
            screen.refresh_all()
            built.clear()
            screen.refresh_all()
            assert built == []
            app.world = source.after(unchanged.REBUILD_AFTER.total_seconds())
            screen.refresh_all()
            assert built == [app.world]

    monkeypatch.setattr(project_parts, "board_rows", rows)
    asyncio.run(second_world())


def test_reading_an_unchanged_trace_leaves_the_days_records_alone(tmp_path: Path) -> None:
    """Only the open starts are looked at again, never the day's records one by one."""

    class Unread(dict[str, object]):
        def get(self, *_asked: object) -> object:
            msg = "a record of today was read again"
            raise AssertionError(msg)

    trace = tmp_path / "follow.jsonl"
    trace.write_text("", encoding="utf-8")
    tail = trace_tail.TraceTail(trace)
    tail.read(START)
    hour_before_midnight = START.replace(hour=0) - timedelta(hours=1)
    early = START.replace(hour=1)
    started = {**_event("loop.picked", 1), "occurred_at": hour_before_midnight.isoformat()}
    tail.today = [Unread() for _ in range(50)]
    tail.open = {1: started}
    tail.midnight = None
    read = tail.read(early)
    assert read[0] is started
    assert len(read) == 51
