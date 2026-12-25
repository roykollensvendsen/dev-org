"""The project's Quality tab: grades per system, layer and module (issue #1668)."""

from __future__ import annotations

import asyncio
import functools
import json
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from rich.style import Style
from textual.app import App, ComposeResult
from textual.widgets import DataTable, TabbedContent
from textual.widgets import _data_table as data_table_module

from dev_org.core.quality import deliveries as quality_deliveries
from dev_org.core.quality import delivery_effect as quality_delivery_effect
from dev_org.core.quality import jobs as quality_jobs
from dev_org.core.quality import measure as core_quality
from dev_org.follow import module_work
from dev_org.tui import quality_head, screens
from dev_org.tui.quality import effect, hotspots
from dev_org.tui.quality import rows as quality_rows
from dev_org.tui.quality import screen as quality_tab
from dev_org.tui.quality.screen import Explain, QualityTab
from dev_org.tui.quality.table import QualityTable
from dev_org.tui.tests import real_trace_fixture
from dev_org.tui.tests.complexity_door import python_adapter
from dev_org.tui.tests.key_rounds import best_of_rounds
from dev_org.tui.tests.test_top_key_speed import LIMIT
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

if TYPE_CHECKING:
    from rich.text import Text

PACKAGE = Path(__file__).resolve().parents[2]


@functools.cache
def _measured() -> str:
    return json.dumps(core_quality.measure(PACKAGE / "tui", adapter=python_adapter()))


def _doc() -> dict[str, Any]:
    """The same measure ``dev-org quality --json`` runs on a few real modules, measured once."""
    return dict(json.loads(_measured()))


async def _until_read(pilot: Any) -> None:
    """Wait until the tab has drawn what it read, however busy the machine is; at most 30 s."""
    why = pilot.app.screen.query_one("#quality_why")
    deadline = time.monotonic() + 30
    while "Measuring the code" in str(why.render()):
        assert time.monotonic() < deadline, "the quality tab never drew what it read"
        await pilot.pause(0.05)
    await pilot.pause()


def _names(table: DataTable[Any]) -> list[str]:
    return [str(table.get_row_at(i)[0]) for i in range(table.row_count)]


def _every_module_has_its_row(tab: QualityTab, table: DataTable[Any], doc: dict[str, Any]) -> None:
    assert len(_names(table)) == 1 + len(doc["layers"]) + len(doc["modules"])
    for mod in doc["modules"]:
        assert f"{mod['layer']}/{mod['module']}" in tab.keys
    first = doc["modules"][0]
    cells = [str(c) for c in table.get_row_at(tab.keys.index(f"{first['layer']}/{first['module']}"))]
    assert first["module"] in cells[0]
    assert f"{first['over_10']} CC>10, max {first['cc_max']}" in cells[2]
    assert f"{first['upward_imports']} up" in cells[3]
    assert "lines" in cells[5]


def test_the_quality_tab_summary_draws_system_and_layers() -> None:
    doc = _doc()
    asked: list[int] = []

    async def reader() -> dict[str, Any]:
        asked.append(1)
        return doc

    async def press(pilot: Any, key: str) -> None:
        await pilot.press(key)

    async def go() -> None:
        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(140, 40)) as pilot:
            view.speed = 0
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            tabs = view.screen.query_one("#tabs", TabbedContent)
            for _ in range(5):
                await press(pilot, "tab")
            assert tabs.active == "quality"
            await _until_read(pilot)
            tab = view.screen.query_one(QualityTab)
            table = tab.query_one("#quality_t", DataTable)
            assert view.focused is table
            names = _names(table)
            # The whole system first, then one row per layer, worst first.
            assert names[0] == "● whole system"
            assert len(names) == 1 + len(doc["layers"])
            layers = [row["layer"] for row in quality_rows.worst_first(doc)]
            # A layer's name may hold a space ("level 0"): drop the two-word branch before it.
            assert [n.split(" ", 2)[-1] for n in names[1:]] == layers
            grades = {str(table.get_row_at(i)[1]).strip() for i in range(table.row_count)}
            assert grades <= set("ABCDE")
            # Enter folds each layer's modules out, so every module has its row.
            for layer in layers:
                table.move_cursor(row=tab.keys.index(layer))
                await press(pilot, "enter")
                assert tab.keys[table.cursor_row] == layer
            _every_module_has_its_row(tab, table, doc)
            why = str(tab.query_one("#quality_why").render())
            assert f"System {doc['system']['grade']}" in why
            assert "bottleneck" in why
            for _ in range(3):
                await press(pilot, "down")
            await press(pilot, "question_mark")
            assert isinstance(view.screen, Explain)
            await press(pilot, "escape")
            await press(pilot, "shift+tab")
            await press(pilot, "tab")
            assert tabs.active == "quality"
            await pilot.pause(quality_tab.READ_AFTER_S + 0.2)
            assert asked == [1]  # read once, not on every key or visit

    asyncio.run(go())


@pytest.mark.speed
def test_switching_to_the_quality_tab_and_moving_its_rows_stays_inside_a_fifth_of_a_second() -> None:
    # A larger real document: the commands, some 70 modules, every layer folded out.
    doc = core_quality.measure(PACKAGE / "commands", adapter=python_adapter())
    # From the last layer up, Enter folds each layer out and Up reaches the one above it.
    keys = (
        ["tab"] * 5
        + ["end"]
        + ["enter", "up"] * len(doc["layers"])
        + ["down"] * 20
        + ["pagedown", "end", "home"]
    )
    keys += ["question_mark", "escape", "shift+tab", "tab"]
    # Where the document's arrival is timed, as a step of its own after the key that showed the tab.
    arrive = 5
    steps = [*keys[:arrive], "rows arrive", *keys[arrive:]]

    async def run() -> list[float]:
        took: list[float] = []
        # Reading takes a process or a file read, never no time at all: the document arrives
        # once the key that showed the tab is timed, so each is timed on its own.
        ready = asyncio.Event()

        async def reader() -> dict[str, Any]:
            await ready.wait()
            return doc

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(140, 40)) as pilot:
            view.speed = 0
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            for i, key in enumerate(keys):
                if i == arrive:
                    cpu = time.process_time()
                    ready.set()
                    await pilot.pause(quality_tab.READ_AFTER_S + 0.2)
                    took.append(time.process_time() - cpu)
                cpu = time.process_time()
                await pilot.press(key)
                await pilot.pause()
                took.append(time.process_time() - cpu)
            assert len(view.screen.query_one(QualityTab).keys) == 1 + len(doc["layers"]) + len(doc["modules"])
        return took

    # Processor time, best of five rounds per key, as test_top_key_speed measures (issue #1624).
    best = best_of_rounds(run, LIMIT, skip={i for i, step in enumerate(steps) if step == "shift+tab"})
    # Shift+Tab leaves for Stats and pays for drawing Stats, which test_top_key_timing
    # times; it is pressed so the Tab after it times coming back to this tab.
    slow = {
        f"{i}:{steps[i]}": round(t, 3) for i, t in enumerate(best) if t >= LIMIT and steps[i] != "shift+tab"
    }
    assert not slow, f"keys over {LIMIT} s: {slow}"


def test_coming_back_to_the_quality_tab_draws_no_row_again(monkeypatch: Any) -> None:
    doc = _doc()
    drawn: list[int] = []
    # Counts each cell Textual's own table draws, under the cells the Quality table keeps.
    textual_draw = vars(DataTable)["_render_cell"]

    def counting(self: DataTable[Any], row_index: int, *rest: Any, **more: Any) -> Any:
        drawn.append(row_index)
        return textual_draw(self, row_index, *rest, **more)

    monkeypatch.setattr(DataTable, "_render_cell", counting)

    async def reader() -> dict[str, Any]:
        return doc

    async def go() -> None:
        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(140, 40)) as pilot:
            view.speed = 0
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            for _ in range(5):
                await pilot.press("tab")
            await _until_read(pilot)
            await pilot.press("shift+tab", "tab")
            await pilot.pause()
            drawn.clear()
            # Leaving the tab and coming back changes the table's focus twice, and nothing else.
            await pilot.press("shift+tab", "tab")
            await pilot.pause()
            assert view.screen.query_one("#tabs", TabbedContent).active == "quality"

    asyncio.run(go())
    assert drawn, "the header is drawn again"
    assert all(row < 0 for row in drawn), "a row was drawn again although nothing in it changed"


def _chars(lines: list[list[Any]]) -> list[tuple[str, Any]]:
    """Each character of a drawn cell with the style it is shown in."""
    return [(char, seg.style or Style.null()) for line in lines for seg in line for char in seg.text]


def test_the_quality_table_draws_each_cell_as_textual_would() -> None:
    doc = _doc()

    async def reader() -> dict[str, Any]:
        return doc

    async def go() -> None:
        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(140, 40)) as pilot:
            view.speed = 0
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            for _ in range(5):
                await pilot.press("tab")
            await _until_read(pilot)
            tab = view.screen.query_one(QualityTab)
            tab.open_layers = frozenset(layer["layer"] for layer in doc["layers"])  # module rows too
            tab.draw()
            await pilot.pause()
            table = view.screen.query_one(QualityTable)
            assert table.row_count == 1 + len(doc["layers"]) + len(doc["modules"])
            textual_draw = vars(DataTable)["_render_cell"]
            style = table.rich_style
            for row in range(table.row_count):
                for col, column in enumerate(table.ordered_columns):
                    width = column.get_render_width(table)
                    for cursor in (False, True):
                        pre, post = table.cell_styles(row, col, style, cursor=cursor, hover=False)
                        ours = table.draw_line(table.get_row_at(row)[col], width, pre, post)
                        theirs = textual_draw(table, row, col, style, width, cursor=cursor, hover=False)
                        assert _chars([ours]) == _chars(theirs), (row, col, cursor)

    asyncio.run(go())


def test_folding_out_every_layer_measures_no_cell_and_keeps_the_set_widths(monkeypatch: Any) -> None:
    doc = _doc()
    measured: list[object] = []
    textual_measure = vars(data_table_module)["measure"]  # the table's own import of Rich's measure

    def counting(*args: Any, **kwargs: Any) -> int:
        measured.append(args[1])
        return int(textual_measure(*args, **kwargs))

    async def reader() -> dict[str, Any]:
        return doc

    async def go() -> None:
        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(140, 40)) as pilot:
            view.speed = 0
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            for _ in range(5):
                await pilot.press("tab")
            await _until_read(pilot)
            monkeypatch.setattr(data_table_module, "measure", counting)
            tab = view.screen.query_one(QualityTab)
            tab.open_layers = frozenset(layer["layer"] for layer in doc["layers"])
            tab.draw()
            await pilot.pause()
            table = view.screen.query_one(QualityTable)
            assert table.row_count == 1 + len(doc["layers"]) + len(doc["modules"])
            # Each column keeps the width it was given, and the table is exactly that wide.
            widths = [column.get_render_width(table) for column in table.ordered_columns]
            pad = 2 * table.cell_padding
            assert widths == [width + pad for _, width in quality_rows.COLUMNS]
            assert table.virtual_size.width == sum(widths)

    asyncio.run(go())
    assert not measured, f"{len(measured)} cells were measured for widths no column uses"


def test_the_tree_draws_the_system_layers_and_open_modules() -> None:
    doc = _doc()
    rows = quality_rows.tree(doc)
    assert next(key for key, _ in rows) == "system"
    assert len(rows) == 1 + len(doc["layers"])
    assert all(len(cells) == len(quality_rows.COLUMNS) for _, cells in rows)
    layer = doc["layers"][0]["layer"]
    opened = quality_rows.tree(doc, frozenset({layer}))
    inside = [m for m in doc["modules"] if m["layer"] == layer]
    assert len(opened) == len(rows) + len(inside)
    assert quality_rows.tree({}) == []


def test_the_bottleneck_names_the_worst_dimension() -> None:
    doc = {
        "system": {
            "grade": "C",
            "grades": {"complexity": "B", "coupling": "E", "coverage": None, "size": "E"},
            "upward_imports": 7,
            "files_over_800": 3,
        }
    }
    line = quality_rows.bottleneck(doc)
    assert "System C" in line
    assert "coupling E" in line  # coupling wins the tie with size
    assert "7 imports up the layers, 0 modules in cycles, 0 in the zone of pain" in line
    assert quality_rows.bottleneck({}) == ""


def test_the_quality_line_leads_with_the_painful_modules_by_name() -> None:
    system = {
        "grade": "B",
        "grades": {"coupling": "E"},
        "upward_imports": 7,
        "zone_of_pain": ["core.board", "runtime", "state"],
        "painful": ["state", "core.board"],
        "painful_count": 2,
    }

    async def drawn() -> str:
        async def reader() -> dict[str, Any]:
            return {"system": system, "layers": [], "modules": []}

        class Host(App[None]):
            def compose(self) -> ComposeResult:
                yield QualityTab(reader=reader)

        host = Host()
        async with host.run_test(size=(120, 40)) as pilot:
            tab = host.query_one(QualityTab)
            tab.shown()
            await _until_read(pilot)
            return str(tab.query_one("#quality_why").render())

    line = asyncio.run(drawn())
    assert "2 painful to change (state, core.board), 7 imports up the layers" in line
    assert line.index("painful") < line.index("3 in the zone of pain")
    assert "0 painful to change, 7 imports" in quality_rows.bottleneck({"system": {**system, "painful": []}})


def test_the_tab_reads_the_kept_document_and_never_measures(tmp_path: Path, monkeypatch: Any) -> None:
    measured: list[int] = []
    monkeypatch.setattr(core_quality, "measure", lambda *_a, **_k: measured.append(1))
    monkeypatch.setattr(core_quality, "documents_folder", lambda: tmp_path)
    monkeypatch.setattr(core_quality, "head_commit", lambda _root: "abc123")
    monkeypatch.setattr(quality_tab, "checkout", lambda: tmp_path)
    assert asyncio.run(quality_tab.read_quality()) == {}
    doc = {"schema": core_quality.SCHEMA, "commit": "abc123", "system": {"grade": "B"}}
    core_quality.keep_document(tmp_path, doc)
    assert asyncio.run(quality_tab.read_quality()) == doc
    assert not measured


def _graded_doc() -> dict[str, Any]:
    """The real measure with coverage, extra jobs and when it was measured, as a kept document holds them."""
    doc = _doc()
    doc["measured_at"], doc["commit"] = "2026-12-18T13:05:00+00:00", "abcdef0123456789"
    for record in [doc["system"], *doc["layers"], *doc["modules"]]:
        record["coverage"] = 85.0
        record["grades"]["coverage"] = "B"
    jobs = {mod["module"]: {"extra_jobs": i % 2} for i, mod in enumerate(doc["modules"])}
    return quality_jobs.attach(doc, jobs)  # as dev-org quality grades responsibility


def _open_every_layer(view: Any, doc: dict[str, Any]) -> tuple[QualityTab, QualityTable]:
    tab = view.screen.query_one(QualityTab)
    tab.open_layers = frozenset(layer["layer"] for layer in doc["layers"])
    tab.draw()
    return tab, view.screen.query_one(QualityTable)


def _shown(doc: dict[str, Any], size: tuple[int, int], check: Any) -> None:
    async def reader() -> dict[str, Any]:
        return doc

    async def go() -> None:
        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=size) as pilot:
            view.speed = 0
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            for _ in range(5):
                await pilot.press("tab")
            await _until_read(pilot)
            tab, table = _open_every_layer(view, doc)
            await pilot.pause()
            check(tab, table)

    asyncio.run(go())


def test_the_quality_summary_has_the_demos_columns() -> None:
    doc = _graded_doc()

    def check(tab: QualityTab, table: QualityTable) -> None:
        head = str(tab.query_one("#quality_head").render())
        # The demo's line of sub-views, Summary first, and when and where it was measured.
        assert all(name in head for name in quality_head.VIEWS)
        assert head.index("Summary") < head.index("Hotspots") < head.index("Ratchet & trend")
        assert "measured 18.12 14.05 at abcdef01" in head  # 13.05 UTC is 14.05 in Oslo
        labels = [str(column.label) for column in table.ordered_columns]
        assert labels == [
            "system/layer/module",
            "",
            "complexity",
            "coupling",
            "coverage",
            "size",
            "responsibility",
        ]
        system = [str(c) for c in table.get_row_at(0)]
        assert system[4] == "B 85%"  # the coverage, not a dash
        jobs = sum(m["jobs"]["extra_jobs"] for m in doc["modules"])
        # the demo's "E 53 extra jobs": the grade's letter, then the count with its space
        assert system[6] == f"{doc['system']['grades']['responsibility']} {jobs} extra jobs"
        layer = doc["layers"][0]["layer"]
        inside = sum(m["jobs"]["extra_jobs"] for m in doc["modules"] if m["layer"] == layer)
        letter = doc["layers"][0]["grades"]["responsibility"]
        cell = table.get_row_at(tab.keys.index(layer))[6]
        assert str(cell) == f"{letter} {inside} extra jobs"
        assert cell.spans[0].style == f"bold {quality_rows.GRADE_COLOUR[letter]}"
        odd = doc["modules"][1]
        cells = [str(c) for c in table.get_row_at(tab.keys.index(f"{odd['layer']}/{odd['module']}"))]
        assert cells[4].strip() == "85%"
        assert cells[6].strip() == "1 extra jobs"

    # The demo's width: all eleven views fit one line there, as in the draft (issue #3097).
    _shown(doc, (160, 40), check)


def test_the_quality_summary_fits_120_columns() -> None:
    doc = _graded_doc()
    # As large as dev-org's own measure of 19 Dec, with a share of complex functions over 10%.
    doc["system"]["lines"], doc["system"]["files_over_800"] = 107_635, 7
    doc["system"]["upward_imports"], doc["system"]["cc_max"] = 62, 68
    doc["system"]["over_10"], doc["system"]["functions"] = 269, 2000
    # Thirty modules of 32 extra jobs keep the total at three digits however the folder grows.
    doc["modules"] = doc["modules"][:30]
    for i, mod in enumerate(doc["modules"]):
        mod["module"] = f"{i:03}_a_module_with_a_long_name"  # cut to the room its column keeps
        mod["jobs"] = {"extra_jobs": 32}  # the view itself had 32 extra jobs on 19 Dec

    def check(tab: QualityTab, table: QualityTable) -> None:
        tab.draw()
        # The table is no wider than the room it has, so it never scrolls sideways.
        assert table.virtual_size.width <= table.scrollable_content_region.width, (
            table.virtual_size.width,
            table.scrollable_content_region.width,
        )
        assert table.max_scroll_x == 0
        # Every header and every cell fits inside its column, so nothing is cut.
        for col, (label, width) in enumerate(quality_rows.COLUMNS):
            assert len(label) <= width, label
            for row in range(table.row_count):
                cell = table.get_row_at(row)[col]
                assert cell.cell_len <= width, (row, label, str(cell))
        head = str(tab.query_one("#quality_head").render())
        assert all(len(line) <= 120 for line in head.splitlines())

    _shown(doc, (120, 40), check)


def test_each_hotspot_shows_who_works_on_its_module_once_the_board_answers(monkeypatch: Any) -> None:
    names = ("claimed", "reviewed", "waiting", "done", "alone")
    doc = {"modules": [{"module": name, "lines": 100, "over_10": 9 - i} for i, name in enumerate(names)]}
    work = {
        "claimed": [{"issue": n, "state": "working", "pr": None} for n in (5, 4, 3)],
        "reviewed": [{"issue": 6, "state": "pr", "pr": 60}, {"issue": 7, "state": "ready", "pr": None}],
        "waiting": [{"issue": 8, "state": "ready", "pr": None}],
        "done": [{"issue": 9, "state": "merged", "pr": 90}],
    }
    answered = threading.Event()

    async def kept() -> dict[str, Any]:
        return dict(doc)

    def board() -> dict[str, Any]:
        assert answered.wait(30)
        return work

    # The tab's own reader, with stand-ins for the kept document, the trace, the history and GitHub.
    monkeypatch.setattr(quality_tab, "read_quality", kept)
    monkeypatch.setattr(quality_tab, "read_history", list)
    monkeypatch.setattr(quality_deliveries, "recent", dict)
    monkeypatch.setattr(module_work, "read", board)

    class Host(App[None]):
        def compose(self) -> ComposeResult:
            yield QualityTab()

    async def go() -> tuple[list[Text], list[Text]]:
        host = Host()
        async with host.run_test(size=(120, 40)) as pilot:
            tab = host.query_one(QualityTab)
            table = tab.query_one("#quality_t", DataTable)
            tab.shown()
            await _until_read(pilot)
            tab.action_view(1)
            assert tab.view == hotspots.VIEW
            before = [table.get_row_at(i)[-1] for i in range(table.row_count)]
            answered.set()
            await host.workers.wait_for_complete()
            assert table.virtual_size.width <= 120
            return before, [table.get_row_at(i)[-1] for i in range(table.row_count)]

    before, after = asyncio.run(go())
    assert [cell.plain for cell in before] == ["?"] * len(names)  # unknown, which is not "nobody"
    assert [cell.plain for cell in after] == ["▶#5 ▶#4 +1", "PR #60 #7", "#8", "✓#9", "\N{EN DASH}"]
    assert [str(cell.spans[0].style) for cell in after[:4]] == ["bold yellow", "cyan", "white", "green"]


def _effect_week(modules: float | None, red: float | None, attempts: float | None, n: int) -> dict[str, Any]:
    def one(value: float | None) -> dict[str, Any]:
        return {"value": value, "deliveries": n if value is not None else 0}

    return {
        "modules_per_merged_delivery": one(modules),
        "first_ci_red_share": one(red),
        "attempts_per_merged_issue": one(attempts),
    }


def _effect_doc() -> dict[str, Any]:
    doc = _doc()
    doc["delivery_effect"] = {
        "last_7_days": _effect_week(2, 0.25, 1.5, 4),
        "7_days_before": _effect_week(3, 0.1, 1.5, 6),
    }
    return doc


def test_the_summary_shows_what_decoupling_did_for_deliveries_in_both_weeks() -> None:
    def check(tab: QualityTab, _table: QualityTable) -> None:
        shown = tab.query_one("#quality_effect")
        assert shown.display
        lines = str(shown.render()).splitlines()
        assert "last 7 days" in lines[0]
        assert "7 days before" in lines[0]
        assert "2 from 4" in lines[1]
        assert "3 from 6" in lines[1]
        assert "↓ better" in lines[1]
        assert "25% from 4" in lines[2]
        assert "10% from 6" in lines[2]
        assert "↑ worse" in lines[2]
        assert "1.5 from 4" in lines[3]
        assert "= same" in lines[3]
        tab.action_view(1)  # another view hides the lines
        assert not shown.display

    _shown(_effect_doc(), (140, 40), check)


def test_a_week_without_deliveries_shows_a_dash_and_never_zero() -> None:
    doc = {"delivery_effect": {"last_7_days": None, "7_days_before": _effect_week(None, None, None, 0)}}
    lines = str(effect.lines(doc)).splitlines()[1:]
    assert len(lines) == len(effect.MEASURES)
    for line in lines:
        cells = line.split()
        assert cells.count(effect.NONE) == 2
        assert "0" not in cells
        assert "better" not in line
        assert "worse" not in line
    assert effect.lines({}) is None  # a document without the block draws no lines


def test_the_tab_reads_the_delivery_effect_from_dev_orgs_own_trace(monkeypatch: Any) -> None:
    """The real loader, not a test document, puts the delivery effect on the tab."""

    async def kept() -> dict[str, Any]:
        return _doc()  # a kept document without the block, as dev-org quality keeps it

    async def no_work(_self: Any, _doc: dict[str, Any]) -> None:
        return None

    monkeypatch.setattr(quality_tab, "read_quality", kept)
    monkeypatch.setattr(quality_tab, "dev_orgs_own", lambda _doc: True)
    monkeypatch.setattr(quality_tab, "read_history", list)
    monkeypatch.setattr(QualityTab, "_load_work", no_work)
    monkeypatch.setattr(quality_deliveries, "recent", dict)
    monkeypatch.setattr(quality_delivery_effect, "recent", lambda: _effect_doc()["delivery_effect"])

    async def go() -> str:
        view: Any = DevOrgTop(World())
        async with view.run_test(size=(140, 40)) as pilot:
            view.speed = 0
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            for _ in range(5):
                await pilot.press("tab")
            await _until_read(pilot)
            return str(view.screen.query_one("#quality_effect").render())

    shown = asyncio.run(go())
    assert "2 from 4" in shown
    assert "↓ better" in shown


@pytest.mark.speed
def test_switching_to_the_quality_tab_with_the_delivery_effect_stays_inside_a_fifth_of_a_second() -> None:
    doc = _doc()
    trace = real_trace_fixture.full_trace()
    doc["delivery_effect"] = quality_delivery_effect.delivery_effect(
        trace, quality_deliveries.source_module, real_trace_fixture.NOW.timestamp()
    )
    keys = ["tab"] * 5 + ["shift+tab", "tab"]

    async def run() -> list[float]:
        took: list[float] = []

        async def reader() -> dict[str, Any]:
            return doc

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(140, 40)) as pilot:
            view.speed = 0
            await view.push_screen(screens.ProjectScreen("shop"))
            await pilot.pause()
            for i, key in enumerate(keys):
                cpu = time.process_time()
                await pilot.press(key)
                await pilot.pause(quality_tab.READ_AFTER_S + 0.2 if i == 4 else None)
                took.append(time.process_time() - cpu)
            assert view.screen.query_one("#quality_effect").display
        return took

    best = best_of_rounds(run, LIMIT, skip={5})
    slow = {f"{i}:{keys[i]}": round(t, 3) for i, t in enumerate(best) if t >= LIMIT and i != 5}
    assert not slow, f"keys over {LIMIT} s: {slow}"
