"""The Stats tab's charts of whether the work is effective (issue #2144).

Merged per start, Main red and Failures diagnosed are counted from a small
fixed record, and each chart is photographed for the likeness check beside
the demo's ``docs/design/tui-demo/stats_demo.py`` charts 7, 8 and 9. The real
tab has Time in checks as chart 7, so its pictures are numbered 8, 9 and 10.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from textual.widgets import TabbedContent

from dev_org.commands import stats as stats_cmd
from dev_org.tui import screens, stats_series
from dev_org.tui import stats as stats_tab
from dev_org.tui.tests import shots as picture_folder
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

NOW = datetime(2026, 12, 17, 14, 32, tzinfo=UTC)
START = stats_cmd.window_start(NOW, 24)


def _at(minutes: int) -> str:
    return (START + timedelta(minutes=minutes)).isoformat()


def _ev(kind: str, minutes: int, task: str = "t1", **payload: object) -> dict[str, object]:
    return {"event_type": kind, "occurred_at": _at(minutes), "task_id": task, "payload": payload}


RECORD = [
    _ev("loop.picked", 10, "t1"),
    _ev("loop.picked", 30, "t2"),
    _ev("loop.picked", 80, "t1"),
    _ev("pr.merged", 100, "t2", pr=7),
    _ev("loop.picked", 200, "t3"),
    _ev("main.red", 130),
    _ev("main.red", 140),
    _ev("main.green", 190),
    _ev("main.red", 24 * 60 - 20),
    _ev("delivery.ended", 50, "t1", pr_opened=False),
    _ev("delivery.ci_red", 60, "t2", pr=7),
    _ev("loop.failed", 210, "t3"),
    _ev("failure.diagnosed", 70, "t1", result="pr"),
    _ev("failure.diagnosed", 75, "t2", result="issue"),
    _ev("failure.diagnosed", 220, "t3", result="unclear"),
]
PRS: list[dict[str, object]] = [{"number": 8, "mergedAt": _at(110)}]


def test_merged_per_start_counts_starts_merges_and_issues_started_again() -> None:
    got: Any = stats_series.yield_(RECORD, PRS, START, 24)
    assert got["block"] == 2
    assert got["started"][:2] == [3, 1]
    assert got["merged"][:2] == [2, 0]
    assert got["again"][:2] == [1, 0]
    assert sum(got["started"]) == 4


def test_main_red_counts_the_minutes_of_each_hour_until_green_or_now() -> None:
    now = START + timedelta(hours=24)
    got: Any = stats_series.red_minutes(RECORD, START, 24, now)
    assert got[2] == 50.0  # red from 2:10 to 3:00
    assert got[3] == 10.0  # until green at 3:10
    assert got[23] == 20.0  # still red at the end of the window
    assert sum(got) == 80.0


def test_failures_diagnosed_counts_failures_and_how_each_diagnosis_ended() -> None:
    got: Any = stats_series.diagnoses(RECORD, START, 24)
    assert (got["pr"][0], got["issue"][0], got["none"][0]) == (1, 1, 0)
    assert (got["pr"][1], got["issue"][1], got["none"][1]) == (0, 0, 1)
    assert got["failures"][:2] == [2, 1]


def test_the_three_charts_are_photographed_beside_the_demo() -> None:
    recorded = stats_series.Recorded(RECORD)

    async def reader(window: str) -> dict[str, object]:
        return stats_cmd.stats_document([], PRS, now=NOW, window=window, recorded=recorded)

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
            await pilot.pause(stats_tab.READ_AFTER_S + 0.3)
            tab = view.screen.query_one(stats_tab.StatsTab)
            for i, name in ((7, "8-yield"), (8, "9-red"), (9, "10-diagnosed")):
                tab.action_chart(i)
                await pilot.pause(0.2)
                shots[f"{name}-bars"] = view.export_screenshot(title=f"dev-org top: stats, {name}")
            tab.action_chart(7)
            await pilot.press("v")
            await pilot.pause(0.2)
            shots["8-yield-curve"] = view.export_screenshot(title="dev-org top: stats, 8-yield")
        return shots

    shots = asyncio.run(go())
    target = picture_folder.folder()
    for name, svg in shots.items():
        (target / f"stats-{name}.svg").write_text(svg)
    plain = {name: svg.replace("&#160;", " ") for name, svg in shots.items()}
    assert "Merged per start" in plain["8-yield-bars"]
    assert "Main red" in plain["9-red-bars"]
    assert "Failures diagnosed" in plain["10-diagnosed-bars"]
    assert shots["8-yield-bars"] != shots["8-yield-curve"]
