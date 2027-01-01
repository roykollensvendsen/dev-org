"""The project's Upkeep tab reads as the approved demo on the same trace (issue #1839)."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from textual.widgets import DataTable, Static, TabbedContent

from dev_org.entries.cli.upkeep import build, read_from
from dev_org.entries.tui import screens, upkeep
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.upkeep import Runs, UpkeepTab
from dev_org.entries.tui.world import World

DEMO = Path(__file__).resolve().parents[5] / "docs" / "design" / "tui-demo"
NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


def _at(hours_ago: float) -> str:
    return (NOW - timedelta(hours=hours_ago)).isoformat().replace("+00:00", "Z")


def _record(event: str, hours_ago: float, **payload: object) -> str:
    return json.dumps({"event_type": event, "occurred_at": _at(hours_ago), "payload": payload})


def _trace() -> list[str]:
    """A recorded trace: a refill, a failing sweep, an idle split check, an old quality run."""
    lines = [_record("backlog.refilled", 2, filed=[1, 2])]
    lines += [_record("ci.red_swept", 3, pr=12), _record("ci.red_sweep_failed", 1, error="gh refused")]
    lines += [_record("loop.split_proposal", 0.1 * i, flags="none") for i in range(25)]
    lines += [_record("quality.kept", 30)]
    lines += ['{"event_type": "tmp.swept", "payload": {}}']  # a record without a time
    return lines


WATCH = ["11:58:01 rig advanced to " + "a" * 40, "11:59:02 loop started"]


def _load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"upkeep_demo_{name}", DEMO / f"{name}.py")
    assert spec
    assert spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _cells(table: DataTable[Any]) -> tuple[list[tuple[str, int]], list[list[str]]]:
    cols = [(str(c.label), c.width) for c in table.columns.values()]
    rows = [[str(getattr(c, "plain", c)) for c in table.get_row_at(i)] for i in range(table.row_count)]
    return cols, rows


WIDTHS = (80, 120, 160)
Tables = dict[int, tuple[list[tuple[str, int]], list[list[str]]]]


async def _demo_tables(data: Path) -> Tables:
    """The demo's table at each width, from one run resized in turn: one start costs less."""
    demo = _load("upkeep_demo")
    demo.DATA = data
    app = demo.UpkeepDemo()
    tables: Tables = {}
    async with app.run_test(size=(WIDTHS[0], 40)) as pilot:
        for width in WIDTHS:
            await pilot.resize_terminal(width, 40)
            await pilot.pause()
            tables[width] = _cells(app.query_one("#jobs", DataTable))
    return tables


async def _open_tab(view: Any, pilot: Any) -> UpkeepTab:
    view.speed = 0
    await view.push_screen(screens.ProjectScreen("shop"))
    await pilot.pause()
    # Straight to the tab: stepping through Stats and Quality would start their readers too.
    view.screen.query_one("#tabs", TabbedContent).active = "quality"
    view.screen.action_next_tab()  # what Tab does on the Quality tab
    assert view.screen.query_one("#tabs", TabbedContent).active == "upkeep"
    await pilot.pause(upkeep.READ_AFTER_S + 0.3)
    tab: UpkeepTab = view.screen.query_one(UpkeepTab)
    return tab


async def _tab_tables() -> Tables:
    """The tab's table at each width, from one run resized in turn."""
    view: Any = DevOrgTop(World())

    async def reader() -> dict[str, Any]:
        return build(_trace(), WATCH, now=NOW)

    view.upkeep_reader = reader
    tables: Tables = {}
    async with view.run_test(size=(WIDTHS[0], 40)) as pilot:
        tab = await _open_tab(view, pilot)
        for width in WIDTHS:
            await pilot.resize_terminal(width, 40)
            await pilot.pause()
            tables[width] = _cells(tab.query_one("#upkeep_t", DataTable))
    return tables


def test_upkeep_tab_matches_demo(tmp_path: Path) -> None:
    trace, log, data = tmp_path / "follow.jsonl", tmp_path / "night-watch.log", tmp_path / "upkeep.json"
    trace.write_text("\n".join(_trace()) + "\n")
    log.write_text("\n".join(WATCH) + "\n")
    _load("upkeep_build").main(trace, log, data, now=NOW)
    assert json.loads(data.read_text())["jobs"] == build(_trace(), WATCH, now=NOW)["jobs"]
    demo, tab = asyncio.run(_demo_tables(data)), asyncio.run(_tab_tables())
    for width in WIDTHS:
        assert tab[width] == demo[width], width
    assert len(tab[80][0]) < len(tab[160][0])  # the "on" column shows only when there is room
    # The live reader builds the same document from the files on disk.
    assert read_from(trace, log, now=NOW)["jobs"][0]["job"] == "Write new issues"


def test_upkeep_states_follow_the_trace() -> None:
    jobs = {j["job"]: j for j in build(_trace(), WATCH, now=NOW)["jobs"]}
    assert jobs["Write new issues"]["state"] == "ok"
    assert jobs["Write new issues"]["did"] == "1 of 1 did something"
    # Red: a run failed, or 20 runs or more achieved nothing.
    assert jobs["Send failed PRs back"]["state"] == "bad"
    assert jobs["Send failed PRs back"]["did"] == "1 done, 1 failed"
    assert jobs["Find too-big issues"]["state"] == "bad"
    # Unseen: no record in 24 hours, whether never, only long ago, or only without a time.
    assert jobs["File quality issues"]["state"] == "unseen"
    assert jobs["File quality issues"]["did"] == "not recorded"
    assert jobs["Measure quality"]["state"] == "unseen"
    assert jobs["Measure quality"]["did"] == "nothing in 24 h"
    assert jobs["Clear temp files"]["state"] == "unseen"
    assert jobs["Clear temp files"]["did"] == "1 records without a time"


def test_enter_on_a_job_shows_its_last_runs() -> None:
    async def go() -> str:
        view: Any = DevOrgTop(World())

        async def reader() -> dict[str, Any]:
            return build(_trace(), WATCH, now=NOW)

        view.upkeep_reader = reader
        async with view.run_test(size=(120, 40)) as pilot:
            tab = await _open_tab(view, pilot)
            assert view.focused is tab.query_one("#upkeep_t", DataTable)
            await pilot.press("down")
            await pilot.press("enter")
            await pilot.pause()
            assert isinstance(view.screen, Runs)
            text = str(view.screen.query_one("#upkeep_runs", Static).render())
            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(view.screen, Runs)
            return text

    text = asyncio.run(go())
    # "Prepare stuck issues" is second and has no record; the first row's runs are shown by time.
    assert "Prepare stuck issues" in text
    assert "No run of this job is in dev-org's record." in text
    runs = upkeep.runs_text(build(_trace(), WATCH, now=NOW)["jobs"][4]).plain
    assert "19.12 12.00  failed: gh refused" in runs
    assert "19.12 10.00  handed a red PR back  PR 12" in runs
