"""The project's Stats tab and the ``dev-org stats`` document behind it (issue #1449)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from textual.widgets import OptionList, TabbedContent

from dev_org.entries.commands import stats as stats_cmd
from dev_org.entries.tui import screens
from dev_org.entries.tui import stats as stats_tab
from dev_org.entries.tui.stats import StatsTab
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import World

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

NOW = datetime(2026, 12, 17, 14, 32, tzinfo=UTC)


def _trace(tmp_path: Path) -> Path:
    def at(minutes_ago: int) -> str:
        return (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")

    rows = [
        {"event_type": "pr.merged", "occurred_at": at(2)},  # 14:30, the current hour
        {"event_type": "pr.merged", "occurred_at": at(20)},  # 14:12
        {"event_type": "pr.merged", "occurred_at": at(70)},  # 13:22
        {"event_type": "pr.opened", "occurred_at": at(70)},  # not a merge
        {"event_type": "pr.merged", "occurred_at": at(60 * 30)},  # outside 24 h
    ]
    path = tmp_path / "follow.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows) + "not json\n")
    return path


def test_stats_counts_the_recorded_traces_merges_per_hour(tmp_path: Path) -> None:
    since = stats_cmd.window_start(NOW, 24)
    merges = stats_cmd.read_merge_events(_trace(tmp_path), since - timedelta(hours=1))
    doc = stats_cmd.stats_document(merges, [], now=NOW, window="24h")
    assert doc["format"] == "dev-org.view.v1"
    assert doc["view"] == "stats"
    per_hour = doc["merges"]["per_hour"]  # type: ignore[index]
    assert len(per_hour) == 24
    assert per_hour[-1] == 2
    assert per_hour[-2] == 1
    assert sum(per_hour) == 3


def test_github_merge_times_win_over_the_trace() -> None:
    prs: list[dict[str, object]] = [
        {"number": 1, "mergedAt": "2026-12-17T10:05:00Z"},
        {"number": 2, "mergedAt": None},
    ]
    doc = stats_cmd.stats_document([NOW], prs, now=NOW, window="48h")
    per_hour = doc["merges"]["per_hour"]  # type: ignore[index]
    assert len(per_hour) == 48
    assert sum(per_hour) == 1
    assert per_hour[-5] == 1


async def _until_read(pilot: Any, asked: list[str], count: int) -> None:
    """Wait for the tab's ``count``-th read, a few seconds at most, rather than a fixed delay."""
    for _ in range(250):
        if len(asked) >= count:
            return
        await pilot.pause(0.02)


def test_stats_tab_keys_pick_charts_and_change_tabs_not_focus(monkeypatch: pytest.MonkeyPatch) -> None:
    # The tab waits before it reads so the key that showed it is drawn first;
    # this test is about the keys, so it waits less (issue #6918).
    monkeypatch.setattr(stats_tab, "READ_AFTER_S", 0.01)
    asked: list[str] = []

    async def reader(window: str) -> dict[str, object]:
        asked.append(window)
        return stats_cmd.stats_document([NOW - timedelta(minutes=5)], [], now=NOW, window=window)

    async def no_quality() -> dict[str, object]:
        return {}

    async def go() -> None:
        view: Any = DevOrgTop(World())
        view.stats_reader = reader
        # The last Tab shows Quality; its real read is not what this test is about (issue #6918).
        view.quality_reader = no_quality
        async with view.run_test(size=(120, 38)) as pilot:
            view.speed = 0
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            tabs = view.screen.query_one("#tabs", TabbedContent)
            for _ in range(4):
                await pilot.press("tab")
            await pilot.pause()
            assert tabs.active == "stats"
            stats = view.screen.query_one(StatsTab)
            assert view.focused is stats
            await _until_read(pilot, asked, 1)
            assert asked == ["24h"]
            await pilot.press("3")
            assert stats.chart == 2
            await pilot.press("up")
            await pilot.press("up")
            assert stats.chart == 0
            assert stats.query_one("#pick", OptionList).highlighted == 0
            await pilot.press("v")
            assert stats.curve
            await pilot.press("w")
            await _until_read(pilot, asked, 2)
            assert asked == ["24h", "48h"]
            await pilot.press("tab")
            assert tabs.active == "quality"
            await pilot.press("shift+tab")
            assert tabs.active == "stats"
            assert view.screen.query_one(StatsTab) is stats

    asyncio.run(go())
