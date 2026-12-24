"""The real Quality tab shows what the approved demo shows (issue #1704).

The owner approved ``docs/design/tui-demo/quality_demo.py`` on 18 Dec 2026.
The demo and the real tab run side by side at 160 by 44 cells, both fed the
numbers in ``quality-measured.json``; the real tab gets them converted to the
measurement document of ADR-DEV-040. For each view the real tab has, the text
inside the tab must read as the demo's. Each compared screen is saved as an
SVG under ``docs/design/tui-demo/shots/quality/real/``; a plain run saves it in
a temporary folder, and ``DEVORG_UPDATE_SHOTS=1`` writes the committed ones.

Coupling hotspots has its own approved demo, ``quality_draft.py`` (22 Dec 2026,
issue #3094), and so has the work column of Hotspots (issue #3096). Their tables
are compared column for column, in text and in colour.

A difference passes only when it is listed in ``ACCEPTED`` with the link to
the owner's or the supervisor's written acceptance and its reason.
"""

from __future__ import annotations

import asyncio
import copy
import functools
import html
import importlib.util
import json
import pathlib
import re
import sys
import tempfile
from typing import TYPE_CHECKING, Any

import pytest
from textual.widgets import DataTable, TabbedContent

from dev_org.tui import screens
from dev_org.tui.quality import coupling, hotspots, sublevels
from dev_org.tui.quality.screen import QualityTab
from dev_org.tui.tests import number_columns, shots
from dev_org.tui.tests.test_top_matches_demo import CELL
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

if TYPE_CHECKING:
    from types import ModuleType

ROOT = pathlib.Path(__file__).resolve().parents[4]
DEMO_DIR = ROOT / "docs" / "design" / "tui-demo"
DEMO = DEMO_DIR / "quality_demo.py"
MEASURED = DEMO_DIR / "quality-measured.json"
DRAFT = DEMO_DIR / "quality_draft.py"
DRAFT_MEASURED = DEMO_DIR / "quality-draft.json"
SIZE = (160, 44)

#: The views of the demo, in its order. A view the real tab has is compared;
#: a later slice of epic #1608 moves its view from NOT_BUILT to BUILT.
BUILT = ["summary"]
NOT_BUILT = {
    "hotspots": "issue #1698",
    "modules": "issue #1698",
    "complexity": "issue #1699",
    "layers": "issue #1700",
    "jobs": "issue #1701",
    "coverage": "issue #1702",
    "trend": "issue #1702",
}

#: Differences accepted in writing, by the owner or by the supervisor on his
#: behalf: (view, line number) -> (link to the acceptance, reason). Empty at first.
ACCEPTED: dict[tuple[str, int], tuple[str, str]] = {}


def _load_demo(name: str = "quality_demo_reference", path: pathlib.Path = DEMO) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def measured() -> dict[str, Any]:
    """The demo's numbers as the measurement document of ADR-DEV-040.

    The demo keeps a module's extra jobs at the top of its record; the document
    keeps them under the module's ``jobs``.
    """
    doc: dict[str, Any] = copy.deepcopy(json.loads(MEASURED.read_text()))
    for record in [*doc.get("modules", []), *doc.get("layers", [])]:
        record.setdefault("jobs", {"extra_jobs": record.get("extra_jobs", 0)})
    return doc


#: One piece of text in a screenshot: its place across, its row's height on the page, its characters.
DRAWN = re.compile(r'<text [^>]*x="([0-9.]+)" y="([0-9.]+)"[^>]*>([^<]*)</text>')


def _placed(svg: str) -> list[str]:
    """A screenshot's rows with every text in its own column.

    A picture leaves out blank runs, so joining its texts end to end would hide
    a number standing in the wrong place.
    """
    rows: dict[float, str] = {}
    for x, y, chars in DRAWN.findall(svg):
        row = rows.get(float(y), "")
        rows[float(y)] = row.ljust(round(float(x) / CELL)) + html.unescape(chars).replace("\xa0", " ")
    return [rows[y] for y in sorted(rows)]


def _region_text(svg: str, region: Any) -> list[str]:
    """The rows of a screenshot that a widget covers, cut to its columns."""
    rows = _placed(svg)
    rows += [""] * (region.y + region.height - len(rows))
    return [
        row[region.x : region.x + region.width].rstrip() for row in rows[region.y : region.y + region.height]
    ]


def _folder() -> pathlib.Path:
    target = (
        DEMO_DIR / "shots" / "quality" / "real"
        if shots.updating()
        else pathlib.Path(tempfile.mkdtemp(prefix="dev-org-quality-"))
    )
    target.mkdir(parents=True, exist_ok=True)
    return target


async def _shoot(app: Any, pilot: Any, view: str) -> str:
    app.animation_level = "none"
    await pilot.pause(0.3)
    app.screen.refresh(layout=True)
    await pilot.wait_for_scheduled_animations()
    await pilot.pause()
    return str(app.export_screenshot(title=f"dev-org top: quality {view}"))


async def _demo_view(view: str) -> list[str]:
    demo = _load_demo()
    app = demo.QualityDemo()
    async with app.run_test(size=SIZE) as pilot:
        app.speed = 0
        await pilot.pause()
        app.action_view([key for key, _ in demo.VIEWS].index(view))
        svg = await _shoot(app, pilot, view)
        return _region_text(svg, app.query_one(demo.Quality).region)


async def _real_view(view: str, doc: dict[str, Any] | None = None, shown: str = "Summary") -> list[str]:
    doc = doc or measured()

    async def reader() -> dict[str, Any]:
        return doc

    app: Any = DevOrgTop(World())
    app.quality_reader = reader
    async with app.run_test(size=SIZE) as pilot:
        app.speed = 0
        await app.push_screen(screens.ProjectScreen("shop"))
        await pilot.pause()
        app.screen.query_one("#tabs", TabbedContent).active = "quality"
        await pilot.pause(0.3)
        tab = app.screen.query_one(QualityTab)
        for _ in range(tab.BUILT.index(shown)):
            await pilot.press("right")
        svg = await _shoot(app, pilot, view)
        (_folder() / f"{view}.svg").write_text(svg)
        return _region_text(svg, tab.region)


@functools.cache
def _screens(view: str) -> tuple[list[str], list[str]]:
    return asyncio.run(_demo_view(view)), asyncio.run(_real_view(view))


def differences(view: str, demo: list[str], real: list[str]) -> list[str]:
    """Every line where the real tab reads unlike the demo and no acceptance covers it."""
    found = []
    for line in range(max(len(demo), len(real))):
        want = demo[line] if line < len(demo) else ""
        got = real[line] if line < len(real) else ""
        if want != got and (view, line + 1) not in ACCEPTED:
            found.append(f"{view}, line {line + 1}:\n  demo: {want!r}\n  real: {got!r}")
    return found


#: The built views that still read unlike the demo, with no written acceptance
#: yet. Strict: once a view matches, its entry must go, so it cannot drift back.
UNLIKE = {
    "summary": "a table frame, no view bar and a shorter bottleneck line; awaiting written acceptance",
}


@pytest.mark.parametrize(
    "view",
    [
        pytest.param(v, marks=pytest.mark.xfail(strict=True, reason=UNLIKE[v])) if v in UNLIKE else v
        for v in BUILT
    ],
)
def test_the_real_quality_view_reads_the_same_as_the_demo(view: str) -> None:
    demo, real = _screens(view)
    found = differences(view, demo, real)
    assert not found, "\n".join(found)


def test_every_demo_view_is_compared_or_listed_as_not_built() -> None:
    demo = _load_demo()
    keys = [key for key, _ in demo.VIEWS]
    assert sorted(BUILT + list(NOT_BUILT)) == sorted(keys)
    assert not set(BUILT) & set(NOT_BUILT)


def test_every_accepted_difference_names_its_acceptance_and_reason() -> None:
    for (view, line), (link, reason) in ACCEPTED.items():
        assert view in BUILT
        assert line > 0
        assert link.startswith("https://")
        assert reason.strip()


def test_a_difference_names_the_view_the_line_and_both_texts() -> None:
    found = differences("summary", ["same", "demo text"], ["same", "real text"])
    assert found == ["summary, line 2:\n  demo: 'demo text'\n  real: 'real text'"]


@pytest.fixture
def draft(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """The approved draft, loaded so that its numbers and its import path end with the test."""
    monkeypatch.setenv("DEVORG_QUALITY_JSON", str(DRAFT_MEASURED))
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.delitem(sys.modules, "quality_demo", raising=False)
    return _load_demo("quality_draft_reference", DRAFT)


def _draft_document() -> dict[str, Any]:
    """The draft's coupling numbers as module rows of the real document, in the opposite order."""
    drawn = json.loads(DRAFT_MEASURED.read_text())
    lines = {m["module"]: m["lines"] for m in drawn["modules"]}
    modules = [
        {
            **{key: h[key] for key in ("module", "layer", "instability", "distance", "changes", "sdp_clear")},
            "fan_in": h["users"],
            "fan_out": h["uses"],
            "in_pain": h["pain"],
            "lines": lines[h["module"]],
        }
        for h in reversed(drawn["coupling_hotspots"])
    ]
    return {"modules": modules, "system": drawn["system"]}


async def _draft_view(draft: ModuleType, view: str = "coupling") -> list[str]:
    app = draft.Draft()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        app.action_view([key for key, _ in draft.qd.VIEWS].index(view))
        svg = await _shoot(app, pilot, view)
        (_folder() / f"draft-{view}.svg").write_text(svg)  # beside the real tab's, for the pull request
        return _region_text(svg, app.query_one(draft.qd.Quality).region)


def _shared_columns(screen: list[str], width: int, count: int) -> list[str]:
    """The table's header and rows, cut to the columns the draft and the real tab share."""
    top = next(i for i, line in enumerate(screen) if "users" in line and "SDP" in line)
    left = screen[top].index("module")
    margin = 4  # the rank before the module: up to two digits, and a space on each side
    return [line[left - margin : left + width].rstrip() for line in screen[top : top + 1 + count]]


def test_the_coupling_hotspots_screenshot_reads_as_the_approved_drafts(draft: ModuleType) -> None:
    doc = _draft_document()
    count = len(doc["modules"])
    demo = asyncio.run(_draft_view(draft))
    real = asyncio.run(_real_view("coupling", doc, coupling.VIEW))
    header = next(line for line in demo if "users" in line)
    width = header.index("work") - header.index("module")
    want, got = _shared_columns(demo, width, count), _shared_columns(real, width, count)
    assert len(want) == count + 1
    assert differences("coupling", want, got) == []
    assert any(coupling.TITLE in line for line in demo)
    assert any(coupling.TITLE in line for line in real)
    # What issue #3094 asks for beyond the draft stands last; the work column is issue #3096.
    assert next(line for line in real if "users" in line).split()[-3:-1] == ["score", "lines"]


def test_the_drafts_coloured_and_plain_numbers_line_up_as_the_real_views_do(draft: ModuleType) -> None:
    async def run() -> tuple[list[str], list[int]]:
        app = draft.Draft()
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.action_view([key for key, _ in draft.qd.VIEWS].index("coupling"))
            svg = await _shoot(app, pilot, "coupling")
            table = app.query_one("#table", DataTable)
            return number_columns.misplaced(svg, table), number_columns.mixed_columns(table)

    wrong, mixed = asyncio.run(run())
    assert wrong == []
    assert mixed  # a coloured and a plain value share a column


def test_the_coupling_hotspots_have_the_drafts_colours_and_help(draft: ModuleType) -> None:
    drawn = json.loads(DRAFT_MEASURED.read_text())
    grid = draft.coupling(drawn)
    shared = len(grid.columns) - 1  # all but the work column
    want = [[(c.plain, str(c.style)) for c in row[:shared]] for row in grid.rows]
    got = [[(c.plain, str(c.style)) for c in cells[:shared]] for _, cells in coupling.rows(_draft_document())]
    assert got == want
    assert [(label, width) for label, width, _ in grid.columns[:shared]] == list(coupling.COLUMNS[:shared])
    said = [pair for pair in draft.qd.VIEW_HELP["coupling"] if pair[0] != "work"]
    assert [pair for pair in said if pair not in coupling.COLUMN_HELP] == []
    assert {label for label, _ in coupling.COLUMNS[1:]} <= {name for name, _ in coupling.COLUMN_HELP}


def _sublevels_document() -> dict[str, Any]:
    """The draft's sub-levels as the real tab's document keeps them."""
    drawn = json.loads(DRAFT_MEASURED.read_text())
    return {"sublevels": drawn["sublevels"], "system": drawn["system"]}


def _sublevel_table(screen: list[str], rows: int) -> list[str]:
    """A Sub-levels screen's header and rows, cut to the table: no frame and no scroll bar."""
    top = next(i for i, line in enumerate(screen) if "layer / level" in line)
    left = screen[top].index("layer / level")
    right = screen[top].index("most used there") + sublevels.COLUMNS[-1][1]
    return [line[left - 1 : right].rstrip() for line in screen[top : top + 1 + rows]]


def test_the_sublevels_screenshot_reads_as_the_approved_drafts(draft: ModuleType) -> None:
    doc = _sublevels_document()
    count = len(sublevels.rows(doc))  # every layer and sub-level of the draft, one row each
    demo = asyncio.run(_draft_view(draft, "sublevels"))
    real = asyncio.run(_real_view("sublevels", doc, sublevels.VIEW))
    want, got = _sublevel_table(demo, count), _sublevel_table(real, count)
    assert count == 3 + 10 + 8 + 3  # core, commands and service, and their sub-levels
    assert all(line.strip() for line in want)
    assert differences("sublevels", want, got) == []
    assert "core 0" in "\n".join(got)  # the layer's bottom sub-level, with its 91 modules in the draft
    assert any(sublevels.TITLE in line for line in demo)
    assert any(sublevels.TITLE in line for line in real)


#: The sub-levels `dev-org quality --json` measured on main on 25 Dec 2026, for the picture on main's data.
MAIN_SUBLEVELS = DEMO_DIR / "shots" / "quality" / "sublevels-main.json"


def test_the_sublevels_view_draws_mains_own_sub_levels() -> None:
    """Issue #3304: the real view on main's measure, saved as ``real/sublevels-main.svg``, shows every row."""
    doc = json.loads(MAIN_SUBLEVELS.read_text())
    want = sublevels.rows(doc)
    real = "\n".join(asyncio.run(_real_view("sublevels-main", doc, sublevels.VIEW)))
    assert [s["layer"] for s in doc["sublevels"]] == ["core", "commands", "service"]
    assert len(want) == 3 + sum(len(s["levels"]) for s in doc["sublevels"])
    assert sublevels.TITLE in real
    shown = [key for key, cells in want if cells[0].plain.strip() in real]
    # Main has 30 rows; the 44-line screen holds the first 29, and the last is a scroll away.
    assert shown == [key for key, _ in want][:29]


def test_the_sublevels_view_matches_the_demo(draft: ModuleType) -> None:
    """Issue #3304: the columns, the order of views and rows, the colours and the help equal the draft's."""
    drawn = json.loads(DRAFT_MEASURED.read_text())
    grid = draft.sublevels(drawn)
    want = [
        (key, [(c.plain, str(c.style)) for c in row]) for key, row in zip(grid.keys, grid.rows, strict=True)
    ]
    got = [(key, [(c.plain, str(c.style)) for c in cells]) for key, cells in sublevels.rows(drawn)]
    assert got == want  # every row in the draft's order, each cell in its text and colour
    assert [(label, width) for label, width, _ in grid.columns] == list(sublevels.COLUMNS)
    right = [label.justify == "right" for label, _ in sublevels.columns()]
    assert right == [flush for _, _, flush in grid.columns]  # only the count of modules is right-aligned
    names = [name for _, name in draft.qd.VIEWS]
    assert names.index(sublevels.VIEW) == QualityTab.BUILT.index(sublevels.VIEW)  # after Layers & cycles
    assert grid.title == sublevels.TITLE
    assert draft.qd.VIEW_HELP["sublevels"] == list(sublevels.HELP)
    assert sublevels.note(drawn).plain == draft.sublevels_note(drawn).plain


def _hotspots_document() -> dict[str, Any]:
    """The draft's hotspots and the work on them as the real tab's document, in the opposite order."""
    drawn = json.loads(DRAFT_MEASURED.read_text())
    spots = list(reversed(drawn["hotspots"]))
    counts = ("issues", "attempts", "merged", "failed", "conflicts")
    return {
        "modules": [
            {**{k: h[k] for k in ("module", "lines", "changes")}, "over_10": h["findings"]} for h in spots
        ],
        "deliveries": {h["module"]: {k: h.get(k, 0) for k in counts} for h in spots},
        "history_first": {"modules": {}},  # as in the draft, whose first day is not known
        "work": drawn["work"],
        "system": drawn["system"],
    }


def _hotspot_table(screen: list[str]) -> list[str]:
    """A Hotspots screen's header and visible modules, cut to the columns: no frame and no scroll bar."""
    top = next(i for i, line in enumerate(screen) if "/kloc" in line)
    left = screen[top].index("#")
    right = screen[top].index("work") + hotspots.COLUMNS[-1][1]
    lines = [line[left - 2 : right].rstrip() for line in screen[top:]]
    return [lines[0], *(line for line in lines[1:] if re.match(r" *\d+ +\S", line))]


def test_the_hotspots_screenshot_reads_as_the_approved_drafts(draft: ModuleType) -> None:
    demo = _hotspot_table(asyncio.run(_draft_view(draft, "hotspots")))
    real = _hotspot_table(asyncio.run(_real_view("hotspots", _hotspots_document(), hotspots.VIEW)))
    shared = min(len(demo), len(real))  # the two screens keep a different number of lines under the table
    assert shared > 25
    assert differences("hotspots", demo[:shared], real[:shared]) == []
    assert demo[0].endswith("work")
    assert any("▶#" in line for line in demo[:shared])
    assert any("✓#" in line for line in demo[:shared])


def test_the_hotspots_work_has_the_drafts_colours_width_and_help(draft: ModuleType) -> None:
    grid = draft.hotspots(json.loads(DRAFT_MEASURED.read_text()))
    got = {key: cells[-1] for key, cells in hotspots.rows(_hotspots_document())}
    want = dict(zip(grid.keys, (row[-1] for row in grid.rows), strict=True))
    assert {k: (c.plain, str(c.style), c.spans) for k, c in got.items()} == {
        k: (c.plain, str(c.style), c.spans) for k, c in want.items()
    }
    assert hotspots.COLUMNS[-1] == grid.columns[-1][:2]
    said = dict(draft.qd.VIEW_HELP["hotspots"])["work"]
    assert said in hotspots.EXPLAIN
    assert "\ncleanup " not in hotspots.EXPLAIN  # the draft put work in its place
