"""The Quality tab's Coverage and trend views (issues #1702, #3095)."""

from __future__ import annotations

import asyncio
import json
import time
from typing import TYPE_CHECKING, Any

import pytest
from rich.console import Console
from textual.widgets import DataTable, Static

from dev_org.core.observe.quality.quality import deliveries as quality_deliveries
from dev_org.core.observe.quality.quality import measure as quality_measure
from dev_org.entries.tui.quality import coupling_trend
from dev_org.entries.tui.quality import coverage as quality_coverage
from dev_org.entries.tui.quality import trend as quality_trend
from dev_org.entries.tui.quality.screen import Explain, QualityTab
from dev_org.entries.tui.tests.key_rounds import best_of_rounds
from dev_org.entries.tui.tests.test_top_matches_demo import _text
from dev_org.entries.tui.tests.test_tui_quality_jobs import _open, to_view
from dev_org.entries.tui.tests.test_tui_quality_modules import DOC, LIMIT
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import World
from dev_org.service.journal.follow import module_work

if TYPE_CHECKING:
    from pathlib import Path

    from rich.text import Text

TO_COVERAGE = to_view(quality_coverage.VIEW)
TO_TREND = to_view(quality_trend.VIEW)
TO_COUPLING_TREND = to_view(coupling_trend.VIEW)


def _day(day: str, noqa: int, profile: str = "clean 1") -> dict[str, Any]:
    name, version = profile.split()
    return {
        "commit": f"c{day[-2:]}000000",
        "measured_at": f"{day}T12:00:00+00:00",
        "profile": {"name": name, "version": version},
        "system": {
            "noqa": noqa,
            "over_10": 10,
            "functions": 200,
            "files_over_800": 2,
            "lines": 5000,
            "coverage": 81.5,
        },
    }


def test_the_trend_view_marks_a_profile_change() -> None:
    doc = {
        "history": [
            _day("2026-12-01", 40),
            _day("2026-12-02", 38),
            _day("2026-12-03", 38, "clean 2"),
            _day("2026-12-04", 41, "clean 2"),
        ]
    }
    assert quality_trend.changes(doc) == ["2026-12-03"]
    # The ratchet: a rise is red and broken; a fall or the same holds.
    assert quality_trend.step(38, 41).plain == "↑"
    assert quality_trend.step(40, 38).plain == "↓"
    assert quality_trend.step(38, 38).plain == "="
    assert quality_trend.ratchet(doc).plain.startswith("Ratchet broken")
    held = {"history": doc["history"][:3]}
    assert quality_trend.ratchet(held).plain == (
        "Ratchet held: switched-off rules have not risen since 2026-12-01 (40 → 38)"
    )
    # The demo's flat records read the same.
    flat = quality_trend.point({"day": "2026-12-05", "noqa": 3, "commit": "abcdef1234"})
    assert (flat["day"], flat["noqa"], flat["commit"]) == ("2026-12-05", 3, "abcdef12")


def _plain(renderable: object, width: int = 150) -> str:
    console = Console(width=width, record=True, color_system="truecolor")
    console.print(renderable)
    return console.export_text()


def test_the_trend_draws_the_demos_chart_and_small_table() -> None:
    doc = {"history": [_day("2026-12-01", 40), _day("2026-12-02", 38), _day("2026-12-03", 39)]}
    for rec in doc["history"]:
        rec["system"]["functions_over_80"] = 7
    chart = quality_trend.chart(doc, 120, 20)
    text = chart.plain
    assert "Last 3 days on main, one commit per day" in text
    assert "01.12" in text
    assert "03.12" in text
    for _, label, _ in quality_trend.LINES:
        assert label in text
    colours = {str(span.style) for span in chart.spans}
    # Purple, red and cyan in RGB, as the demo shows them: the app theme remaps named colours.
    assert {"#aa78ff", "#eb4646", "#50d2dc"} <= colours
    table = _plain(quality_trend.table(doc))
    head = table.splitlines()[0]
    assert "now" in head
    assert "last day" in head
    assert "01.12" in head
    noqa = next(line for line in table.splitlines() if "switched-off rules" in line)
    assert noqa.split()[-3:] == ["39", "↑", "40"]
    assert "share of all" in table
    assert "5.0%" in table
    # One day only: no small table yet, and the chart still draws.
    one = {"history": doc["history"][:1]}
    assert "no history yet" in _plain(quality_trend.table(one))


def test_the_trend_builds_its_chart_once_for_the_same_days_and_size() -> None:
    doc = {"history": [_day("2026-11-01", 40), _day("2026-11-02", 41)]}
    first = quality_trend.chart(doc, 100, 18)
    hits = quality_trend.drawn.cache_info().hits
    again = quality_trend.chart(doc, 100, 18)
    assert quality_trend.drawn.cache_info().hits == hits + 1
    assert again.plain == first.plain
    # A new day draws a new chart.
    doc["history"].append(_day("2026-11-03", 39))
    assert "Last 3 days" in quality_trend.chart(doc, 100, 18).plain


#: What may stand inside the plot: blanks and the braille dots of the three lines.
PLOT_CELLS = {" "} | {chr(char) for char in range(0x2800, 0x2900)}


def _inside(line: str) -> str:
    """A plot row without its y-axis on the left and its frame on the right."""
    return line.split("│", 1)[-1].split("┤", 1)[-1].rstrip("│")


def test_the_trend_chart_fills_the_view_width_with_nothing_but_its_lines() -> None:
    # A week, so the lines actually slope; measured at every size the view is shown, not
    # cut to the size of the terminal the tests run in (the chart library caps itself there).
    doc = {"history": [_day(f"2026-12-{d:02d}", 40 - d) for d in range(1, 9)]}
    width = 148  # the view's width at 150 x 42, the size the demo and the view are compared at
    rows = quality_trend.chart(doc, width, 22).plain.splitlines()
    assert max(len(row) for row in rows) == width
    # The cells between the frame and the y-axis are only blanks or one of the three lines' braille.
    inside = [_inside(row) for row in rows if row[4:5] in {"│", "┤"}]
    legend = {label for _, label, _ in quality_trend.LINES}
    strays = [row for row in inside if not any(label in row for label in legend) and set(row) - PLOT_CELLS]
    assert not strays


def test_the_trend_shows_the_demos_colours_at_the_compared_size() -> None:
    """The three lines take the demo's RGB colours when drawn at 150 x 42, the size it is compared at."""
    doc = {"history": [_day(f"2026-12-{d:02d}", 40 - d) for d in range(1, 9)]}
    for rec in doc["history"]:
        rec["system"]["functions_over_80"] = 7
    chart = quality_trend.chart(doc, 148, 22)
    colours = {str(span.style) for span in chart.spans}
    # The demo draws what plotext calls yellow as purple; the theme remaps named colours, so RGB wins.
    assert {"#aa78ff", "#eb4646", "#50d2dc"} <= colours


def test_the_coverage_view_lists_the_least_covered_layers_first() -> None:
    doc = {
        "system": {"coverage": 77.0},
        "layers": [
            {"layer": "core", "coverage": 90.0},
            {"layer": "state", "coverage": None},
            {"layer": "tui", "coverage": 55.4},
        ],
    }
    rows = quality_coverage.rows(doc)
    assert [key for key, _ in rows] == ["tui", "core", "state"]
    assert [len(cells) for _, cells in rows] == [3, 3, 3]
    assert rows[0][1][2].plain == "55"
    assert {span.style for span in rows[0][1][1].spans} >= {"red"}
    assert rows[2][1][1].plain == "not measured"
    assert len(rows[0][1][1].plain) == quality_coverage.BAR
    assert "77.0%" in quality_coverage.title(doc)


def test_the_tab_reaches_coverage_and_then_the_trend() -> None:
    async def run() -> None:
        async def reader() -> dict[str, Any]:
            return DOC

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(160, 40)) as pilot:
            await _open(view, pilot)
            tab = view.screen.query_one(QualityTab)
            await pilot.press(*TO_COVERAGE)
            await pilot.pause()
            assert tab.view == quality_coverage.VIEW
            measured = [x for x in DOC.get("layers", []) if x.get("coverage") is not None]
            if measured:
                assert tab.keys[0] == min(measured, key=lambda x: x["coverage"])["layer"]
            await pilot.press("right")
            await pilot.pause()
            table = view.screen.query_one("#quality_t", DataTable)
            chart = view.screen.query_one("#quality_chart", Static)
            assert tab.view == quality_trend.VIEW
            assert not table.display
            assert chart.display
            assert "Ratchet" in str(view.screen.query_one("#quality_why").render()) or not DOC.get("history")
            await pilot.press("left")
            await pilot.pause()
            assert table.display
            assert not chart.display

    asyncio.run(run())


@pytest.mark.speed
def test_switching_to_coverage_and_the_trend_and_moving_rows_stays_inside_a_tenth_of_a_second() -> None:
    keys = [*TO_COVERAGE, "down", "down", "end", "home", "right", "down", "down", "end", "home"]
    keys += ["right", "down", "left", "left"]

    async def run() -> list[float]:
        took: list[float] = []

        async def reader() -> dict[str, Any]:
            return DOC

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(160, 40)) as pilot:
            view.speed = 0
            await _open(view, pilot)
            # The redraw each second is not the key's cost; on a busy machine it lands inside one.
            view.screen.redraw.pause()
            for key in keys:
                cpu = time.process_time()
                await pilot.press(key)
                await pilot.pause()
                took.append(time.process_time() - cpu)
            assert view.screen.query_one(QualityTab).view == quality_coverage.VIEW
        return took

    best = best_of_rounds(run, LIMIT)
    slow = {f"{i}:{keys[i]}": round(t, 3) for i, t in enumerate(best) if t >= LIMIT}
    assert not slow, f"keys over {LIMIT} s: {slow}"


def _coupled(
    day: str, counts: tuple[int, int, int, int, int], store: list[str] | None = None
) -> dict[str, Any]:
    """One kept record: clear breaks, zone of pain, imports up, cycles, modules, and the store's users."""
    clear, pain, up, cycles, modules = counts
    system: dict[str, Any] = {
        "sdp_clear": clear,
        "zone_of_pain": [f"m{i}" for i in range(pain)],
        "upward_imports": up,
        "modules_in_cycles": cycles,
        "modules": modules,
    }
    if store is not None:
        system["whole_store"] = store
    return {"measured_at": f"{day}T12:00:00+00:00", "commit": day, "system": system}


#: A made-up history: two measures on the first day, and the store's users known from the third day.
COUPLED = [
    _coupled("2026-12-01", (9, 9, 9, 9, 90)),
    _coupled("2026-12-01", (4, 6, 8, 2, 100)),
    _coupled("2026-12-02", (5, 6, 7, 2, 1100)),
    _coupled("2026-12-03", (5, 7, 7, 0, 1200), ["core/a.py", "core/b.py", "core/c.py"]),
    _coupled("2026-12-04", (5, 8, 3, 0, 1300), ["core/a.py", "core/b.py"]),
]


def test_the_coupling_trend_shows_each_count_per_day_from_the_kept_history(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The arrows reach the view in the running tab, which reads the real history file."""
    kept = tmp_path / "quality-history.jsonl"
    kept.write_text("".join(json.dumps(rec) + "\n" for rec in COUPLED))
    monkeypatch.setattr(quality_measure, "history_file", lambda: kept)
    monkeypatch.setattr(quality_measure, "latest", lambda _root, _folder=None: dict(DOC))
    monkeypatch.setattr(quality_deliveries, "recent", dict)
    # The Quality tab also reads each module's open work from GitHub off its
    # own thread; without a stand-in the guard catches that call when it
    # lands before the test ends.
    monkeypatch.setattr(module_work, "read", lambda: None)

    async def run() -> tuple[str, str]:
        view: Any = DevOrgTop(World())
        async with view.run_test(size=(160, 44)) as pilot:
            await _open(view, pilot)
            await pilot.pause(0.3)
            await view.workers.wait_for_complete()
            await pilot.press(*TO_COUPLING_TREND)
            await pilot.pause()
            assert view.screen.query_one(QualityTab).view == coupling_trend.VIEW
            shown = _text(view.export_screenshot())
            await pilot.press("question_mark")
            await pilot.pause()
            assert isinstance(view.screen, Explain)
            return shown, _text(view.export_screenshot())

    shown, explained = asyncio.run(run())
    assert "last 4 days on main" in shown
    assert all(day in shown for day in ("01.12", "02.12", "03.12", "04.12"))
    rows = [
        " ".join(line.split())
        for line in _plain(coupling_trend.table(coupling_trend.days(COUPLED))).splitlines()
    ]
    assert rows[:7] == [
        "now last day 01.12",
        "files taking the whole store 2 ↓ 3 (03.12)",
        "clear stability breaks 5 = 4",
        "modules in the zone of pain 8 ↑ 6",
        "imports up the layers 3 ↓ 8",
        "modules in cycles 0 = 2",
        "modules 1,300 ↑ 100",
    ]
    assert all(label in shown for label, _ in coupling_trend.ROWS)
    assert "Still taking the whole store: core/a.py, core/b.py" in shown
    assert "files outside the record store" in explained


def test_the_coupling_trend_starts_the_store_line_on_the_first_day_that_measured_it() -> None:
    points = coupling_trend.days(COUPLED)
    assert [p["whole_store"] for p in points] == [None, None, 3, 2]
    chart = coupling_trend.chart(points, 120, 20)
    rows = [line for line in chart.plain.splitlines() if "┤" in line or "│" in line]
    store = [_columns(chart, row) for row in rows[4:]]
    starts = min(start for row in store for start in row)
    assert starts > 120 // 2  # two of three steps along: nothing is drawn as zero before it
    # A history from before the measure says so, and one day alone has no trend.
    assert coupling_trend.first_value(points[:2], "whole_store") == quality_trend.NONE
    assert "not measured yet" in coupling_trend.rest(COUPLED[:2]).plain
    assert "no history yet" in _plain(coupling_trend.table(points[:1]))
    assert (
        "none; only the entries do"
        in coupling_trend.rest([_coupled("2026-12-05", (0, 0, 0, 0, 1), [])]).plain
    )


def _columns(chart: Text, row: str) -> list[int]:
    """The columns of one chart row drawn in the store line's colour."""
    start = chart.plain.index(row)
    spans = [s for s in chart.spans if str(s.style) == "color(12)"]
    return [s.start - start for s in spans if start <= s.start < start + len(row)]


@pytest.mark.parametrize("size", [(80, 24), (120, 40)])
def test_a_narrow_terminal_keeps_the_coupling_table_and_the_line_under_it_on_screen(
    size: tuple[int, int],
) -> None:
    async def run() -> str:
        async def reader() -> dict[str, Any]:
            return {**DOC, "history": COUPLED}

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=size) as pilot:
            await _open(view, pilot)
            await pilot.press(*TO_COUPLING_TREND)
            await pilot.pause()
            return _text(view.export_screenshot())

    shown = asyncio.run(run())
    assert "modules in cycles" in shown
    assert "Still taking the whole store: core/a.py, core/b.py" in shown
