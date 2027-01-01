"""The Quality tab draws a document measured from a Rust crate as it is (issue #3196, epic #3152)."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from textual.app import App
from textual.widgets import DataTable

from dev_org.core.observe.quality.quality import measure as core_quality
from dev_org.entries.tui import shots, shots_tabs
from dev_org.entries.tui.quality import hotspots, trend
from dev_org.entries.tui.quality import modules as quality_modules
from dev_org.entries.tui.quality import rows as quality_rows
from dev_org.entries.tui.quality import screen as quality_tab
from dev_org.entries.tui.quality.screen import QualityTab
from dev_org.entries.tui.tests.key_rounds import best_of_rounds
from dev_org.entries.tui.tests.test_top_key_speed import LIMIT

if TYPE_CHECKING:
    from collections.abc import Callable

    from textual.app import ComposeResult

FIXTURE = (Path(__file__).resolve().parents[5] / "tests") / "fixtures" / "rust_quality_document.json"
#: Words only dev-org's own Python layers would bring into the tab.
PYTHON_LAYERS = ("core", "agents", "gateway", "state", "commands", "tui", "follow")


def _doc() -> dict[str, Any]:
    return dict(json.loads(FIXTURE.read_text()))


class _Host(App[None]):
    def __init__(self, doc: dict[str, Any], ready: asyncio.Event | None = None) -> None:
        super().__init__()
        self.doc = doc
        self.ready = ready

    def compose(self) -> ComposeResult:
        async def reader() -> dict[str, Any]:
            if self.ready is not None:
                await self.ready.wait()
            return self.doc

        yield QualityTab(reader)

    def on_mount(self) -> None:
        self.query_one(QualityTab).shown()


async def _until_read(pilot: Any) -> None:
    tab = pilot.app.query_one(QualityTab)
    deadline = time.monotonic() + 30
    while not tab.doc:
        assert time.monotonic() < deadline, "the quality tab never drew what it read"
        await pilot.pause(0.05)
    await pilot.pause()


def _cells(tab: QualityTab) -> list[list[str]]:
    table = tab.query_one("#quality_t", DataTable)
    return [[str(c) for c in table.get_row_at(i)] for i in range(table.row_count)]


def _view_cells(view: str, doc: dict[str, Any] | None = None) -> dict[str, list[list[str]]]:
    """Every view's rows drawn from the document, opening every layer of the Summary first."""
    doc = _doc() if doc is None else doc
    drawn: dict[str, list[list[str]]] = {}

    async def go() -> None:
        async with _Host(doc).run_test(size=(160, 50)) as pilot:
            await _until_read(pilot)
            tab = pilot.app.query_one(QualityTab)
            tab.open_layers = frozenset(layer["layer"] for layer in doc["layers"])
            tab.draw()
            for name in QualityTab.BUILT:
                while tab.view != name:
                    tab.action_view(1)
                await pilot.pause()
                drawn[name] = _cells(tab)
            drawn["why"] = [[str(tab.query_one("#quality_why").render())]]

    asyncio.run(go())
    assert view in drawn
    return drawn


def _row_of(rows: list[list[str]], module: str) -> list[str]:
    return next(row for row in rows if any(module in cell for cell in row))


def test_the_quality_tab_draws_a_rust_document() -> None:
    doc = _doc()
    drawn = _view_cells("Summary")
    summary = drawn["Summary"]
    for mod in doc["modules"]:
        # The tree keeps a module's name to its first fifteen characters.
        row = _row_of(summary, mod["module"][:15])
        assert f"{mod['over_10']} CC>10, max {mod['cc_max']}" in row[2]
    for layer in doc["layers"]:
        layer_row = _row_of(summary, layer["layer"])
        assert layer["grade"] in layer_row[1]
    # Hotspots ranks the modules with findings, worst first: parser before lexer.
    hot = [row[1] for row in drawn["Hotspots"]]
    assert hot == ["tinycalc::parser", "tinycalc::lexer"]
    everything = " ".join(cell for rows in drawn.values() for row in rows for cell in row)
    named = [word for word in PYTHON_LAYERS if f" {word} " in f" {everything} " or f"{word}." in everything]
    assert not named, f"the tab names Python layers the document lacks: {named}"


def test_a_module_whose_coverage_is_null_shows_as_not_measured() -> None:
    drawn = _view_cells("Coverage")
    # The coverage column of the Summary tree, and of the Modules table, holds a dash.
    for view, column in (("Summary", 4), ("Modules", 14)):
        cell = _row_of(drawn[view], "tinycalc::eval")[column].strip()
        assert cell == "\N{EN DASH}", (view, cell)
    unmeasured = _row_of(drawn["Coverage"], "level 2")
    assert "not measured" in unmeasured[1]
    assert "0" not in unmeasured[2]


def _recorded() -> dict[str, Any]:
    """What ``dev-org quality`` measured on a small crate, nothing added by hand."""
    return dict(json.loads(shots_tabs.RUST_DOC.read_text(encoding="utf-8")))


def _kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, doc: dict[str, Any], head: str) -> None:
    """Keep ``doc`` beside dev-org's own document, with the view started in a checkout at ``head``."""
    project, own = tmp_path / "project", tmp_path / "dev-org"
    project.mkdir()
    folder = tmp_path / "quality"
    dev_org = {"schema": core_quality.SCHEMA, "commit": "devorg", "adapter": "python", "modules": []}
    core_quality.keep_document(folder, {**dev_org, "measured_at": "2026-12-24", "system": {"grade": "B"}})
    core_quality.keep_document(folder, doc)
    monkeypatch.chdir(project)
    monkeypatch.setattr(core_quality, "documents_folder", lambda: folder)
    monkeypatch.setattr(core_quality, "head_commit", lambda at: head if at == project else "devorg")
    monkeypatch.setattr(quality_tab, "checkout", lambda: own)


def test_a_kept_rust_document_is_listed_with_grades_and_the_worst_modules_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = _recorded()
    _kept(tmp_path, monkeypatch, doc, doc["commit"])
    shown = asyncio.run(quality_tab.read_quality())
    assert (shown["adapter"], shown["commit"]) == ("rust", doc["commit"])
    drawn = _view_cells("Summary", shown)
    assert "bottleneck complexity E" in drawn["why"][0][0]
    for layer in doc["layers"]:
        assert layer["grade"] in _row_of(drawn["Summary"], layer["layer"])[1]
    assert {row[0] for row in drawn["Modules"]} == {"app", "count", "lexer", "main", "parser"}
    for mod in doc["modules"]:
        assert _row_of(drawn["Summary"], mod["module"])
    # Every function of level 1 is too complex, and the highest CC still fits the column uncut.
    crowded = _row_of(drawn["Summary"], "level 1")[2]
    assert crowded == "E  100% CC>10, max 27"
    assert len(crowded) <= dict(quality_rows.COLUMNS)["complexity"]
    # parser holds two functions over complexity 10, lexer one.
    assert [row[1] for row in drawn["Hotspots"]] == ["parser", "lexer"]


def test_dev_orgs_own_checkout_still_shows_dev_orgs_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _kept(tmp_path, monkeypatch, _recorded(), "")
    assert asyncio.run(quality_tab.read_quality())["commit"] == "devorg"


def test_with_nothing_kept_the_tab_names_the_command_that_keeps_a_measurement() -> None:
    async def go() -> str:
        async with _Host({}).run_test(size=(160, 50)) as pilot:
            tab = pilot.app.query_one(QualityTab)
            deadline = time.monotonic() + 30
            while not tab.why and time.monotonic() < deadline:
                await pilot.pause(0.05)
            await pilot.pause()
            return str(tab.query_one("#quality_why").render())

    assert "dev-org quality --record" in asyncio.run(go())


def test_what_the_rust_adapter_does_not_measure_is_never_shown_as_zero() -> None:
    doc = _recorded()
    drawn = _view_cells("Summary", doc)
    dash = "\N{EN DASH}"
    # Summary: coverage and extra jobs, on the system, every layer and every module.
    for row in drawn["Summary"]:
        assert (row[4].strip(), row[6].strip()) == (dash, dash), row
    modules = [label for label, _, _ in quality_modules.COLUMNS]
    for row in drawn["Modules"]:
        assert row[modules.index("cov%")] == row[modules.index("noqa")] == dash
    hot = [label for label, _ in hotspots.COLUMNS]
    for row in drawn["Hotspots"]:
        assert {row[hot.index(name)] for name in ("chg", "issues", "tries", "failed", "confl")} == {dash}
    assert all(row[1:] == ["not measured", ""] for row in drawn["Coverage"])
    assert all(row[-1] == "not measured" for row in drawn["Responsibility"])


def test_a_rust_file_the_adapter_could_not_read_is_drawn_as_not_measured() -> None:
    doc = _recorded()
    unread = ("functions", "cc_mean", "cc_max", "over_10", "over_20", "functions_over_80")
    lexer = next(m for m in doc["modules"] if m["module"] == "lexer")
    for record in (doc["system"], lexer, next(x for x in doc["layers"] if x["layer"] == lexer["layer"])):
        record.update(dict.fromkeys(unread))
        record["grades"]["complexity"] = None
    drawn = _view_cells("Summary", doc)
    assert quality_rows.NOT_MEASURED in _row_of(drawn["Summary"], "whole system")[2]
    assert _row_of(drawn["Summary"], "lexer")[2].strip() == "\N{EN DASH}"
    assert _row_of(drawn["Modules"], "lexer")[3:6] == ["\N{EN DASH}"] * 3


def test_the_trend_draws_no_line_for_a_measure_the_adapter_lacks(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[trend.Line, ...]] = []
    real = trend.drawn
    monkeypatch.setattr(trend, "drawn", lambda *a: (seen.append(a[2]), real(*a))[1])
    system = _recorded()["system"]
    days = [{"measured_at": f"2026-12-2{n}", "system": system} for n in (1, 2)]
    trend.chart({"history": days}, 100, 18)
    values = {label: line for label, _, line in seen[0]}
    assert values["switched-off complexity rules"] == (None, None)
    assert values["functions with CC > 10"] == (3, 3)


def test_the_pull_request_pictures_hold_the_rust_tab_beside_dev_orgs_own() -> None:
    pictures = shots.take_tabs()
    ours, both = (shots.screen_text(pictures[n]) for n in ("tab-quality", shots_tabs.RUST_PICTURE))
    assert ours in both
    rust = both.replace(ours, "")
    assert "whole system" in ours
    assert "level 3" not in ours
    assert "whole system" in rust
    assert "level 3" in rust
    assert pictures[shots_tabs.RUST_PICTURE].count("<svg ") == pictures["tab-quality"].count("<svg ") * 2 + 1


@pytest.mark.speed
@pytest.mark.parametrize("read", [_doc, _recorded], ids=["with coverage", "as measured"])
def test_each_key_on_the_quality_tab_answers_within_a_fifth_of_a_second_on_a_rust_document(
    read: Callable[[], dict[str, Any]],
) -> None:
    doc = read()
    keys = ["end", "enter", "up", "enter", "up", "enter", "down", "home"]
    keys += ["right"] * len(QualityTab.BUILT) + ["s", "S", "question_mark", "escape"]

    async def run() -> list[float]:
        took: list[float] = []
        ready = asyncio.Event()
        async with _Host(doc, ready).run_test(size=(140, 40)) as pilot:
            cpu = time.process_time()
            ready.set()
            await pilot.pause(quality_tab.READ_AFTER_S + 0.2)
            took.append(time.process_time() - cpu)
            for key in keys:
                cpu = time.process_time()
                await pilot.press(key)
                await pilot.pause()
                took.append(time.process_time() - cpu)
        return took

    best = best_of_rounds(run, LIMIT)
    steps = ["rows arrive", *keys]
    slow = {f"{i}:{steps[i]}": round(t, 3) for i, t in enumerate(best) if t >= LIMIT}
    assert not slow, f"keys over {LIMIT} s: {slow}"
