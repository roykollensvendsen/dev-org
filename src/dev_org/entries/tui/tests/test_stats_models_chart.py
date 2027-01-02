"""The Stats tab's chart "PRs by model" and the table under it (issue #4470).

The chart is drawn from the ``models`` part the stats command writes (issue
#4469), so these tests build that document from a few trace records, the way
``dev-org stats --json`` does, and open the tab on it in all three windows.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from textual.widgets import TabbedContent

from dev_org.entries.commands import stats as stats_cmd
from dev_org.entries.commands.stats import stats_series
from dev_org.entries.tui import screens, stats, stats_charts, stats_models_chart
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import World

NOW = datetime(2026, 12, 25, 14, 0, tzinfo=UTC)
CLAUDE = "claude-code/claude-opus-5-5"
CODEX = "codex/gpt-5.5"


def ev(kind: str, minutes_ago: int, task: str, source: str, **payload: object) -> dict[str, object]:
    when = (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "event_type": kind,
        "occurred_at": when,
        "task_id": task,
        "attempt_id": "a1",
        "source": source,
        "payload": payload,
    }


def delivery(
    task: str, pr: int, engine_model: str, minutes_ago: int, *, merged: bool = True
) -> list[dict[str, object]]:
    """The records of one delivery: picked, session started with its model, PR opened, maybe merged."""
    source, _, model = engine_model.partition("/")
    rows = [
        ev("loop.picked", minutes_ago + 60, task, source),
        ev("session.started", minutes_ago + 59, task, source, model=model),
        ev("pr.opened", minutes_ago + 30, task, source, pr=pr),
    ]
    return [*rows, ev("pr.merged", minutes_ago, task, source, pr=pr)] if merged else rows


# Claude merges two PRs, Codex merges one and opens one it never merges.
EVENTS = [
    *delivery("a", 1, CLAUDE, 120),
    *delivery("b", 2, CLAUDE, 300),
    *delivery("c", 3, CODEX, 200),
    *delivery("d", 4, CODEX, 90, merged=False),
]


def document(window: str, events: list[dict[str, object]] = EVENTS) -> dict[str, object]:
    """The stats document the command would print for these records."""
    recorded = stats_series.Recorded(events)
    return stats_cmd.stats_document([], [], now=NOW, window=window, recorded=recorded)


def test_the_stats_tab_draws_prs_by_model_in_every_window() -> None:
    async def reader(window: str) -> dict[str, object]:
        return document(window)

    async def go() -> dict[str, str]:
        view: Any = DevOrgTop(World())
        view.stats_reader = reader
        shots: dict[str, str] = {}
        async with view.run_test(size=(120, 38)) as pilot:
            view.speed = 0
            view.animation_level = "none"
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            view.screen.query_one("#tabs", TabbedContent).active = "stats"
            await pilot.pause(stats.READ_AFTER_S + 0.3)
            tab = view.screen.query_one(stats.StatsTab)
            tab.action_chart(stats.CHARTS.index("PRs by model"))
            for window in stats.WINDOWS:
                await pilot.pause(stats.READ_AFTER_S + 0.3)
                shots[window] = view.export_screenshot()
                tab.action_window()
        return shots

    shots = asyncio.run(go())
    assert set(shots) == set(stats.WINDOWS)
    for svg in shots.values():
        assert "PRs&#160;by&#160;model" in svg or "PRs by model" in svg
        assert "claude-opus-5-5" in svg
        assert "gpt-5.5" in svg


def test_the_chart_counts_merged_prs_per_model_in_each_window() -> None:
    for window in stats.WINDOWS:
        merged = stats_models_chart.grouped(document(window))
        assert {name: sum(ys) for name, ys in merged.items()} == {CLAUDE: 2, CODEX: 1}
    assert [stats_models_chart.block_hours(h) for h in (24, 48, 168)] == [1, 2, 6]


def test_a_model_keeps_its_colour_in_every_window() -> None:
    names = [stats_models_chart.ranked(document(window)) for window in stats.WINDOWS]
    tints = [dict(zip(n, stats_models_chart.colours(n), strict=True)) for n in names]
    assert tints[0] == tints[1] == tints[2]
    assert tints[0][CLAUDE] != tints[0][CODEX]
    assert stats_models_chart.colours([CODEX, CLAUDE]) == stats_models_chart.colours([CODEX, CLAUDE])


def test_more_than_six_models_are_drawn_with_the_rest_as_other() -> None:
    many = [row for i in range(8) for row in delivery(f"t{i}", 10 + i, f"engine/model-{i}", 60 + i)]
    merged = stats_models_chart.grouped(document("24h", many))
    assert len(merged) == stats_models_chart.TOP + 1
    assert list(merged)[-1] == stats_models_chart.OTHER
    assert sum(merged[stats_models_chart.OTHER]) == 2
    assert stats_models_chart.colours(list(merged))[-1] == stats_models_chart.GREY


def test_the_table_gives_each_models_four_figures_and_a_dash_when_missing() -> None:
    rows = {row.name: row for row in stats_models_chart.rows(document("24h"))}
    # No CI run was recorded, so first-time passes are missing, never 0 of 0.
    assert rows[CLAUDE] == stats_models_chart.Row(CLAUDE, "2", "2", "-", "1")
    assert rows[CODEX] == stats_models_chart.Row(CODEX, "2", "1", "-", "1")
    nothing = stats_models_chart.rows({"models": {"per_hour": {"x/y": {"opened": [1], "merged": [0]}}}})
    assert nothing == [stats_models_chart.Row("x/y", "1", "0", "-", "-")]


def test_the_table_stands_under_the_prs_by_model_chart_only() -> None:
    chart = stats.CHARTS.index("PRs by model")
    assert stats_charts.DRAWERS[chart] is stats_models_chart.draw_models
    assert {chart: stats_models_chart.table} == stats_charts.NOTES
