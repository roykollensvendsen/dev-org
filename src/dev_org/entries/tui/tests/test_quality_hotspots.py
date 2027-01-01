"""The Hotspots ranking, the per-module delivery counts, and the view (issue #1731)."""

from __future__ import annotations

import argparse
import asyncio
import json
from typing import TYPE_CHECKING, Any

from rich.text import Text
from textual.widgets import DataTable, Static

from dev_org.core.observe.quality.quality import deliveries as quality_deliveries
from dev_org.core.observe.quality.quality import groom as quality_groom
from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.entries.commands import quality as quality_command
from dev_org.entries.tui import screens
from dev_org.entries.tui.quality import hotspots
from dev_org.entries.tui.quality import rows as quality_rows
from dev_org.entries.tui.quality.screen import QualityTab
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import World

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

DOC = {
    "modules": [
        {"module": "core", "lines": 2000, "over_10": 4, "changes": 10, "jobs": {"extra_jobs": 1}},
        {"module": "tui", "lines": 1000, "over_10": 9, "changes": 1},
        {"module": "state", "lines": 500, "changes": 40},
    ],
}


def _module(path: str) -> str | None:
    if not path.startswith("src/dev_org/") or "/tests/" in path:
        return None
    return path.removeprefix("src/dev_org/").split("/")[0].removesuffix(".py")


def test_hotspots_rank_findings_times_changes() -> None:
    changes = {"core": 10, "tui": 1, "state": 40}
    spots = quality_groom.hotspots(DOC, changes, {"core": {"failed": 2}})
    assert [h["module"] for h in spots] == ["core", "tui"]
    assert spots[0]["score"] == 50
    assert spots[0]["failed"] == 2


def test_groomer_ranks_by_the_same_score() -> None:
    scores = quality_groom.hotspot_scores(DOC, {"core": 10, "tui": 1})
    assert scores == {"core": 50, "tui": 9}


def _trace(tmp_path: Path) -> Path:
    when = "2026-12-19T10:00:00+00:00"
    old = "2026-01-01T10:00:00+00:00"
    events = [
        {
            "occurred_at": when,
            "task_id": "t-GH-1",
            "event_type": "task.progress",
            "payload": {"files": ["src/dev_org/core/a.py", "tests/test_a.py"]},
        },
        {
            "occurred_at": when,
            "task_id": "t-GH-1",
            "event_type": "delivery.ended",
            "payload": {"pr_opened": False},
        },
        {
            "occurred_at": when,
            "task_id": "t-GH-1",
            "event_type": "delivery.ended",
            "payload": {"pr": 7, "pr_opened": True},
        },
        {"occurred_at": when, "event_type": "pr.merged", "payload": {"pr": 7}},
        {
            "occurred_at": when,
            "event_type": "merge.conflict_returned",
            "payload": {"hunks": ["src/dev_org/tui/x.py"]},
        },
        {
            "occurred_at": old,
            "task_id": "t-GH-2",
            "event_type": "task.progress",
            "payload": {"files": ["src/dev_org/tui/x.py"]},
        },
    ]
    trace = tmp_path / "trace.jsonl"
    trace.write_text("\n".join(json.dumps(e) for e in events) + "\nnot json\n")
    return trace


def test_delivery_counts_on_a_small_fixed_trace(tmp_path: Path) -> None:
    events = quality_deliveries.read_trace(_trace(tmp_path))
    since = 1_766_000_000.0  # mid December 2025, before the recent events and after the old one
    counts = quality_deliveries.delivery_counts(events, _module, since + 31_000_000)
    assert counts["core"] == {"issues": 1, "attempts": 2, "merged": 1, "failed": 1, "conflicts": 0}
    assert counts["tui"]["conflicts"] == 1
    assert counts["tui"]["issues"] == 0


def test_view_rows_follow_the_ranking() -> None:
    doc = {**DOC, "deliveries": {"core": {"attempts": 8, "merged": 1, "failed": 12}}}
    rows = hotspots.rows(doc)
    assert [key for key, _ in rows] == ["core", "tui"]
    cells = rows[0][1]
    assert [c.plain for c in cells[:6]] == ["1", "core", "5", "2.5", "\N{EN DASH}", "10"]
    assert cells[7].plain == "8/1"
    assert cells[7].style == "red"
    assert cells[8].style == "red"
    assert [label.plain for label, _ in hotspots.columns()][-1] == "work"


def test_history_column_gives_the_first_day_and_the_way_it_went() -> None:
    records = [
        {
            "measured_at": "2026-12-04T06:00:00+00:00",
            "modules": {"core": {"lines": 1000, "over_10": 5}, "tui": {"lines": 1000, "over_10": 9}},
        },
        {"measured_at": "2026-12-05T06:00:00+00:00", "modules": {}},
    ]
    doc: dict[str, Any] = {**DOC, "modules": [*DOC["modules"], {"module": "new", "lines": 100, "over_10": 1}]}
    doc["history_first"] = hotspots.first_day(records)
    labels = [label.plain for label, _ in hotspots.columns(doc)]
    assert labels[3:5] == ["/kloc", "04.12"]
    then = {key: cells[4] for key, cells in hotspots.rows(doc)}
    assert (then["core"].plain, then["core"].style) == ("5.0\N{DOWNWARDS ARROW}", "green")
    assert (then["tui"].plain, then["tui"].style) == ("9.0=", "dim")
    assert then["new"].plain == "new"


def test_history_column_rises_red_and_waits_without_history() -> None:
    old = {"day": "2026-12-04", "modules": {"tui": {"lines": 1000, "over_10": 1}}}
    cells = hotspots.cells(1, {"module": "tui", "findings": 9, "lines": 1000, "changes": 1}, old)
    assert (cells[4].plain, cells[4].style) == ("1.0\N{UPWARDS ARROW}", "red")
    assert hotspots.first_day([]) == {}
    assert [label.plain for label, _ in hotspots.columns({})][4] == hotspots.THEN


#: The terminal width the Hotspots picture is drawn at, beside the demo's.
WIDTH = 120


def _hotspots_tab(doc: dict[str, Any]) -> tuple[str, str]:
    """The real Quality tab on its Hotspots view at 120 columns: the header line and the line under it."""

    async def run() -> tuple[str, str]:
        async def reader() -> dict[str, Any]:
            return doc

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(WIDTH, 40)) as pilot:
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            for _ in range(5):
                await pilot.press("tab")
            await pilot.pause(0.4)
            await pilot.press("right")
            await pilot.pause()
            tab = view.screen.query_one(QualityTab)
            assert tab.view == hotspots.VIEW
            table = view.screen.query_one("#quality_t", DataTable)
            assert table.region.right <= WIDTH
            header = "".join(segment.text for segment in table.render_line(0))
            return header, str(view.screen.query_one("#quality_why", Static).render())

    return asyncio.run(run())


def test_the_hotspots_tab_shows_the_history_column_and_the_system_line() -> None:
    system = {"grade": "D", "grades": {"complexity": "E", "size": "B"}, "over_10": 13}
    doc = {**DOC, "system": system, "history_first": {"day": "2026-12-04", "modules": {}}}
    header, why = _hotspots_tab(doc)
    assert "04.12" in header
    assert header.index("/kloc") < header.index("04.12") < header.index("chg")
    assert why == Text.from_markup(quality_rows.bottleneck(doc)).plain
    assert why.startswith(" System D")
    assert "bottleneck complexity E: 13 functions with CC > 10" in why
    assert "Top" not in why


def _graded_doc() -> dict[str, Any]:
    modules = [
        {**row, "grade": "C", "grades": {"complexity": "D", "coverage": None}, "noqa": 2}
        for row in DOC["modules"]
    ]
    return {"commit": "abc", "modules": modules, "deliveries": {"core": {"attempts": 3, "merged": 1}}}


def test_the_command_ranks_the_rows_the_tab_shows_in_the_same_order() -> None:
    doc = _graded_doc()
    tab = hotspots.ranked(doc)
    printed = quality_command.hotspot_rows(doc)
    assert [{k: row[k] for k in want} for row, want in zip(printed, tab, strict=True)] == tab
    assert [row["module"] for row in printed] == [key for key, _ in hotspots.rows(doc)]
    assert printed[0]["found"] == {
        "over_10": 4,
        "noqa": 2,
        "functions_over_80": 0,
        "files_over_800": 0,
        "upward_imports": 0,
        "extra_jobs": 1,
    }


def test_module_changes_count_each_commit_once_per_module() -> None:
    commits = [
        {"entries/tui/app.py", "entries/tui/world.py", "foundation/state/store.py"},
        {"entries/tui/app.py"},
    ]
    assert quality_command.module_changes(commits, quality_profile.Profile()) == {
        "entries.tui": 2,
        "foundation.state": 1,
    }


def test_hotspots_prints_lines_and_json(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(quality_command, "as_the_tab_sees_it", lambda _checkout: _graded_doc())
    assert quality_command.quality_command(argparse.Namespace(hotspots=True, json=False)) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line.split()[1] for line in lines] == ["core", "tui"]
    assert "score    50" in lines[0]
    assert "cc>10 4" in lines[0]
    assert "complexity D" in lines[0]
    assert quality_command.quality_command(argparse.Namespace(hotspots=True, json=True)) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["schema"] == quality_command.HOTSPOTS_SCHEMA
    assert out["hotspots"] == quality_command.hotspot_rows(_graded_doc())


def test_the_json_document_carries_changes_and_deliveries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    kept = {
        "commit": "abc",
        "modules": [{"module": "entries.tui", "lines": 10}, {"module": "foundation.state", "lines": 5}],
    }
    monkeypatch.setattr(quality_command, "kept_or_measured", lambda _checkout: kept)
    monkeypatch.setattr(
        quality_command, "main_commits", lambda _checkout: [{"entries/tui/app.py"}, {"entries/tui/x.py"}]
    )
    monkeypatch.setattr(quality_profile, "load", lambda _c: quality_profile.Profile())
    monkeypatch.setattr(quality_deliveries, "recent", lambda: {"tui": {"attempts": 1}})
    monkeypatch.chdir(tmp_path)
    assert quality_command.quality_command(argparse.Namespace(json=True)) == 0
    out = json.loads(capsys.readouterr().out)
    assert [row["changes"] for row in out["modules"]] == [2, 0]
    assert out["deliveries"] == {"tui": {"attempts": 1}}
