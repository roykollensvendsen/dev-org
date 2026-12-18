"""The Stats tab's Time in checks, and the four parts of Time in each stage (issue #1456).

A small trace and a list of recorded CI runs go through the stats command, so
each test checks what the real document carries, and the tab draws it.
"""

from __future__ import annotations

import asyncio
import json
import pathlib
from datetime import UTC, datetime, timedelta
from typing import Any

from textual.widgets import TabbedContent

from dev_org.commands import stats as stats_cmd
from dev_org.tui import screens, stats_charts, stats_checks, stats_series
from dev_org.tui import stats as stats_tab
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

ROOT = pathlib.Path(__file__).resolve().parents[4]
SHOTS = ROOT / "docs" / "design" / "tui-demo" / "shots" / "real"
NOW = datetime(2026, 12, 17, 14, 32, tzinfo=UTC)
BLOCK = 10  # 12:00-14:00 in a 24 h window of 2 h blocks starting 15:00 the day before


def at(minutes_ago: int) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def ev(kind: str, minutes_ago: int, task: str = "", **payload: object) -> dict[str, object]:
    return {"event_type": kind, "occurred_at": at(minutes_ago), "task_id": task, "payload": payload}


ROWS = [
    # Task a: picked 12:02, checks of 8 minutes measured 12:27, PR 10 opened 12:32, merged 13:32.
    ev("loop.picked", 150, "a", lane=1),
    ev("delivery.checks_measured", 125, "a", checks_time_s=480),
    ev("pr.opened", 120, "a", pr=10),
    ev("delivery.ended", 120, "a", pr_opened=True),
    ev("pr.merged", 60, "a", pr=10),
]
PRS: list[dict[str, object]] = [
    {"number": 10, "createdAt": at(120), "mergedAt": at(60), "closedAt": at(60), "headRefName": "dev-org/a"},
]


def run(branch: str, started_ago: int, minutes: int, conclusion: str = "success") -> dict[str, object]:
    return {
        "headBranch": branch,
        "status": "completed",
        "conclusion": conclusion,
        "createdAt": at(started_ago),
        "startedAt": at(started_ago),
        "updatedAt": at(started_ago - minutes),
    }


RUNS: tuple[dict[str, object], ...] = (
    run("dev-org/a", 118, 8),  # CI on PR 10's branch, 8 minutes
    run("dev-org/b", 105, 5, "failure"),  # another branch, red
    {"headBranch": "dev-org/c", "status": "in_progress", "createdAt": at(10), "updatedAt": at(5)},
)


def _doc(tmp_path: pathlib.Path, window: str = "24h") -> dict[str, Any]:
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(r) + "\n" for r in ROWS))
    since = stats_cmd.window_start(NOW, stats_cmd.WINDOWS[window])
    events = stats_cmd.read_events(trace, since - timedelta(days=1))
    recorded = stats_series.Recorded(events, 2, RUNS)
    return stats_cmd.stats_document([], PRS, now=NOW, window=window, recorded=recorded)


def test_the_document_carries_median_check_minutes_and_failed_ci_runs(tmp_path: pathlib.Path) -> None:
    checks = _doc(tmp_path)["checks"]
    assert checks["block"] == 2
    assert len(checks["local_min"]) == 12
    assert checks["local_min"][BLOCK] == 8.0
    assert checks["ci_min"][BLOCK] == 6.5  # median of 8 and 5; the unfinished run is left out
    assert checks["ci_runs"][BLOCK] == 2
    assert checks["ci_failed"][BLOCK] == 1
    assert sum(checks["ci_runs"]) == 2
    assert _doc(tmp_path, "7d")["checks"]["block"] == 12


def test_ci_is_the_wall_time_of_the_checks_workflow_not_its_short_neighbours() -> None:
    def named(workflow: str, ago: int, seconds: int, conclusion: str = "success") -> dict[str, object]:
        started_ago = ago
        row = run("dev-org/a", started_ago, 0, conclusion)
        row["workflowName"] = workflow
        row["updatedAt"] = (NOW - timedelta(minutes=started_ago) + timedelta(seconds=seconds)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        return row

    recorded = [
        named("checks", 100, 7 * 60 + 6),  # a real CI run: about 7 minutes, start to aggregate result
        named("secrets", 100, 12),
        named("issue-check", 99, 18),
        named("checks", 90, 120, "cancelled"),  # superseded by a newer push
    ]
    runs = stats_checks.ci_runs(recorded)
    start = NOW - timedelta(hours=2)
    ci_min = stats_checks.checks([], runs, start, 2, 2)["ci_min"]
    assert ci_min == [7.1]


def test_time_in_each_stage_splits_a_delivery_into_four_parts(tmp_path: pathlib.Path) -> None:
    stages = _doc(tmp_path)["stages"]
    i = stages["merged"].index(1)
    parts = [stages[k][i] for k in ("engine_min", "local_min", "ci_min", "wait_min")]
    assert parts == [22.0, 8.0, 8.0, 52.0]
    assert sum(parts) == 90.0  # picked 12:02, merged 13:32


def test_the_parts_of_a_delivery_add_up_to_its_time() -> None:
    picked = NOW - timedelta(minutes=100)
    opened = NOW - timedelta(minutes=70)
    merged = NOW
    runs = stats_checks.ci_runs([run("x", 75, 10), run("x", 50, 20, "failure"), run("x", 20, 40)])
    for local in (0.0, 8.0, 45.0):
        part = stats_checks.split(picked, opened, merged, local, runs)
        assert min(part.engine, part.local, part.ci, part.wait) >= 0
        assert abs(part.total - 100.0) < 1e-9
    clipped = stats_checks.split(picked, opened, merged, 8.0, runs)
    assert clipped.ci == 5 + 20 + 20  # the first run clipped at the opening, the last at the merge


def test_the_merged_counts_leave_the_stage_legend_readable_at_120x38() -> None:
    blocks = 12
    doc: dict[str, object] = {
        "stages": {
            "block": 2,
            "engine_min": [30.0] * blocks,
            "local_min": [8.0] * blocks,
            "ci_min": [7.0] * blocks,
            "wait_min": [20.0] * blocks,
            "merged": [11 + i for i in range(blocks)],  # a count above every block, under the legend too
        }
    }

    async def reader(window: str) -> dict[str, object]:
        del window
        return doc

    async def go() -> list[str]:
        view: Any = DevOrgTop(World())
        view.stats_reader = reader
        shots = []
        async with view.run_test(size=(120, 38)) as pilot:
            view.speed = 0
            view.animation_level = "none"
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            view.screen.query_one("#tabs", TabbedContent).active = "stats"
            await pilot.pause(stats_tab.READ_AFTER_S + 0.3)
            await pilot.press("5")
            await pilot.pause(0.1)
            shots.append(view.export_screenshot())
            await pilot.press("v")
            await pilot.pause(0.1)
            shots.append(view.export_screenshot())
        return shots

    for svg in asyncio.run(go()):
        text = svg.replace("&#160;", " ")
        for _, label, _ in stats_charts.STAGE_PARTS:
            assert label.replace(">", "&gt;") in text, label


def test_the_tab_draws_time_in_checks_and_the_four_stages(tmp_path: pathlib.Path) -> None:
    doc = _doc(tmp_path)

    async def reader(window: str) -> dict[str, object]:
        del window
        return doc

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
            for key, name in (("5", "stages"), ("7", "checks")):
                await pilot.press(key)
                await pilot.pause(0.1)
                shots[f"{key}-{name}-bars"] = view.export_screenshot(title=f"dev-org top: stats, {name}")
                await pilot.press("v")
                await pilot.pause(0.1)
                shots[f"{key}-{name}-curve"] = view.export_screenshot(title=f"dev-org top: stats, {name}")
                await pilot.press("v")
        return shots

    shots = asyncio.run(go())
    text = {k: v.replace("&#160;", " ") for k, v in shots.items()}
    assert "later slice" not in "".join(text.values())
    assert "CI on GitHub" in text["5-stages-bars"]
    assert "local checks" in text["5-stages-bars"]
    assert "Time in checks" in text["7-checks-bars"]
    assert "1/2" in text["7-checks-bars"]
    assert shots["7-checks-bars"] != shots["7-checks-curve"]
    SHOTS.mkdir(parents=True, exist_ok=True)
    for name, svg in shots.items():
        (SHOTS / f"stats-{name}.svg").write_text(svg)
