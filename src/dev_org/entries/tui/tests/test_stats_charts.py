"""The Stats tab's PRs by state, Lanes in use, How deliveries end and Time in each stage (issue #1450).

A small trace is written to disk and read back through the stats command, so
each test checks what the real document carries, and the tab draws it.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from textual.widgets import TabbedContent

from dev_org.entries.commands import stats as stats_cmd
from dev_org.entries.commands.stats import stats_series
from dev_org.entries.tui import screens, stats_charts
from dev_org.entries.tui import stats as stats_tab
from dev_org.entries.tui.tests import shots as picture_folder
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import World

if TYPE_CHECKING:
    import pathlib

NOW = datetime(2026, 12, 17, 14, 32, tzinfo=UTC)
START = stats_cmd.window_start(NOW, 24)  # 15:00 the day before


def at(minutes_ago: int) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def ev(kind: str, minutes_ago: int, task: str = "", **payload: object) -> dict[str, object]:
    return {"event_type": kind, "occurred_at": at(minutes_ago), "task_id": task, "payload": payload}


ROWS = [
    # Task a: picked 14:00 yesterday-relative, PR 10 opened 30 min later, merged 60 min after that.
    ev("loop.picked", 150, "a", lane=1),
    ev("pr.opened", 120, "a", pr=10),
    ev("delivery.ended", 120, "a", pr_opened=True),
    ev("pr.merged", 60, "a", pr=10),
    # Task b: a draft, on lane 2.
    ev("loop.picked", 140, "b", lane=2),
    ev("delivery.ended", 100, "b", pr_opened=True, draft=True),
    # Task c: fails.
    ev("loop.picked", 90, "c", lane=1),
    ev("loop.failed", 80, "c"),
    # PR states in the hour 13:00-14:00 (60..92 minutes ago).
    ev("delivery.waiting_on_ci", 85, pr=10),
    ev("delivery.waiting_on_ci", 84, pr=10),
    ev("delivery.waiting_on_ci", 70, pr=11),
    ev("merge.rebase_blocked", 75, pr=12),
    ev("loop.merge", 65, **{"pass": "#13 (a PR the operator holds back; protected)"}),
    ev("pr.opened", 5000, "old", pr=99),  # far outside the window
]
PRS: list[dict[str, object]] = [
    {"number": 10, "createdAt": at(120), "mergedAt": at(60), "closedAt": at(60)},
    {"number": 11, "createdAt": at(30 * 60), "mergedAt": None, "closedAt": None},
    {"number": 12, "createdAt": at(100), "mergedAt": None, "closedAt": at(10)},
]


def _doc(tmp_path: pathlib.Path, window: str = "24h", lanes: int = 2) -> dict[str, Any]:
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(r) + "\n" for r in ROWS) + "not json\n")
    since = stats_cmd.window_start(NOW, stats_cmd.WINDOWS[window])
    events = stats_cmd.read_events(trace, since - timedelta(days=1))
    recorded = stats_series.Recorded(events, lanes)
    return stats_cmd.stats_document([], PRS, now=NOW, window=window, recorded=recorded)


def test_prs_by_state_counts_each_line_per_hour(tmp_path: pathlib.Path) -> None:
    states = _doc(tmp_path)["states"]
    assert list(states) == ["open", "waiting on CI", "in conflict", "held for you"]
    hour = 22  # 13:00-14:00, the hour before the current one
    assert states["waiting on CI"][hour] == 2  # PRs 10 and 11, PR 10 counted once
    assert states["in conflict"][hour] == 1
    assert states["held for you"][hour] == 1
    assert sum(states["waiting on CI"]) == 2
    # At 14:00 PRs 10 (merged 13:32) is gone; 11 and 12 are open.
    assert states["open"][hour] == 2
    assert states["open"][-1] == 1  # PR 12 closed at 14:22
    assert states["open"][0] == 1  # only PR 11, opened 30 h ago


def test_lanes_in_use_never_rise_above_the_configured_lanes(tmp_path: pathlib.Path) -> None:
    lanes = _doc(tmp_path, lanes=1)["lanes"]
    assert lanes["capacity"] == 1
    assert max(lanes["in_use"]) == 1
    two = _doc(tmp_path, lanes=2)["lanes"]
    assert max(two["in_use"]) == 2  # tasks a and b overlap
    step = two["per_hour_steps"]
    # 12:10 (140 min ago): a and b both working.
    assert two["in_use"][(22 - 1) * step + 2 + 2] == 2  # 12:20
    assert two["in_use"][-1] == 0


def test_how_deliveries_end_counts_prs_drafts_and_failures(tmp_path: pathlib.Path) -> None:
    ends = _doc(tmp_path)["outcomes"]
    assert sum(ends["PR opened"]) == 1
    assert sum(ends["draft or partial"]) == 1
    assert sum(ends["failed"]) == 1
    assert ends["PR opened"][21] == 1  # 12:32


def test_time_in_each_stage_gives_median_minutes_and_merges_per_block(tmp_path: pathlib.Path) -> None:
    stages = _doc(tmp_path)["stages"]
    assert stages["block"] == 2
    assert len(stages["engine_min"]) == 12
    assert sum(stages["merged"]) == 1
    i = stages["merged"].index(1)
    assert stages["engine_min"][i] == 30.0
    assert stages["wait_min"][i] == 60.0
    assert _doc(tmp_path, "48h")["stages"]["block"] == 4
    assert _doc(tmp_path, "7d")["stages"]["block"] == 12


class _Pen:
    """A stand-in for plotext that keeps the colour of every line and bar it is asked to draw."""

    def __init__(self) -> None:
        self.colours: list[object] = []

    def _keep(self, *args: object, color: object = None, label: object = None, **kw: object) -> None:
        """Keep the colour of each named series; a bar's later pieces carry no name (issue #6901)."""
        del args, kw
        if label:
            self.colours.extend(color if isinstance(color, list) else [color])

    plot = bar = stacked_bar = multiple_bar = _keep

    def __getattr__(self, name: str) -> Any:
        return self._ignore

    @staticmethod
    def _ignore(*args: object, **kw: object) -> None:
        del args, kw


class _Plot:
    def __init__(self) -> None:
        self.plt = _Pen()


def test_no_two_series_in_one_chart_share_a_colour(tmp_path: pathlib.Path) -> None:
    doc = _doc(tmp_path)
    doc["skips"] = {name: [1, 2] for name in ("lanes full", "mystery", "too big", "other", "new kind")}
    for place, draw in stats_charts.DRAWERS.items():
        for curve in (False, True):
            plot = _Plot()
            draw(plot, doc, curve=curve)
            got = plot.plt.colours
            assert None not in got, (place, curve)
            assert len(set(map(str, got))) == len(got), (place, curve, got)


def test_a_name_keeps_its_colour_and_an_unknown_one_gets_a_free_spare() -> None:
    assert stats_charts.colours(["failed"]) == stats_charts.colours(["PR opened", "failed"])[1:]
    got = stats_charts.colours(["open", "mystery", "cyan thing", "waiting on CI"])
    assert got[0] == stats_charts.SERIES_COLOURS["open"]
    assert len(set(got)) == 4
    assert got[1:3] == [stats_charts.CYAN, stats_charts.GREEN]


def test_two_names_that_share_a_colour_still_differ_in_one_chart() -> None:
    got = stats_charts.colours(["waits for the owner", "waits for you", "too big", "too big, must be split"])
    assert got[0] == stats_charts.PINK
    assert got[2] == stats_charts.RED
    assert len(set(got)) == 4


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


#: The effectiveness charts by their place, whether ``v`` is on, and the fixed colours they must draw.
EFFECT_COLOURS = {
    (7, False): (stats_charts.CYAN, stats_charts.GREEN, stats_charts.ORANGE),
    (7, True): (stats_charts.GREEN,),
    (8, False): (stats_charts.RED,),
    (9, False): (stats_charts.GREEN, stats_charts.YELLOW, stats_charts.RED),
}


def _effect_shots(doc: dict[str, Any]) -> dict[tuple[int, bool], str]:
    async def reader(window: str) -> dict[str, object]:
        del window
        return doc

    async def go() -> dict[tuple[int, bool], str]:
        view: Any = DevOrgTop(World())
        view.stats_reader = reader
        shots: dict[tuple[int, bool], str] = {}
        async with view.run_test(size=(120, 38)) as pilot:
            view.speed = 0
            view.animation_level = "none"
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            view.screen.query_one("#tabs", TabbedContent).active = "stats"
            await pilot.pause(stats_tab.READ_AFTER_S + 0.3)
            tab = view.screen.query_one(stats_tab.StatsTab)
            for place, curve in EFFECT_COLOURS:
                tab.action_chart(place)
                if curve:
                    await pilot.press("v")
                await pilot.pause(0.2)
                shots[place, curve] = view.export_screenshot()
                if curve:
                    await pilot.press("v")
        return shots

    return asyncio.run(go())


def test_the_effectiveness_charts_draw_the_fixed_colours_in_the_picture(tmp_path: pathlib.Path) -> None:
    doc = _doc(tmp_path)
    doc["yield"] = {"block": 2, "started": [4] * 12, "merged": [2] * 12, "again": [1] * 12}
    doc["red"] = {"minutes": [30.0] * 24}
    doc["diagnosed"] = {"block": 2, "failures": [6] * 12, "pr": [2] * 12, "issue": [2] * 12, "none": [2] * 12}
    shots = _effect_shots(doc)
    for key, want in EFFECT_COLOURS.items():
        svg = shots[key].lower()
        missing = [_hex(rgb) for rgb in want if _hex(rgb) not in svg]
        assert not missing, (key, missing)


def test_the_tab_draws_all_four_charts_as_bars_and_curves(tmp_path: pathlib.Path) -> None:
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
            for key, name in (("2", "states"), ("3", "lanes"), ("4", "outcomes"), ("5", "stages")):
                await pilot.press(key)
                await pilot.pause(0.1)
                shots[f"{key}-{name}-bars"] = view.export_screenshot(title=f"dev-org top: stats, {name}")
                await pilot.press("v")
                await pilot.pause(0.1)
                shots[f"{key}-{name}-curve"] = view.export_screenshot(title=f"dev-org top: stats, {name}")
                await pilot.press("v")
        return shots

    shots = asyncio.run(go())
    assert "later slice" not in "".join(shots.values())
    assert "held" in shots["2-states-bars"]
    assert "of 2" in shots["3-lanes-bars"].replace("&#160;", " ")
    assert "failed" in shots["4-outcomes-bars"]
    assert shots["4-outcomes-bars"] != shots["4-outcomes-curve"]
    assert "engine" in shots["5-stages-bars"]
    assert shots["5-stages-bars"] != shots["5-stages-curve"]
    target = picture_folder.folder()
    for name in (
        "2-states-bars",
        "3-lanes-bars",
        "4-outcomes-bars",
        "4-outcomes-curve",
        "5-stages-bars",
        "5-stages-curve",
    ):
        (target / f"stats-{name}.svg").write_text(shots[name])
