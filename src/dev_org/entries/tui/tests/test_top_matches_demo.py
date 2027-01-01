"""The moved dev-org top shows exactly what the approved demo shows (issue #1230).

Both apps run side by side on the demo's made-up world with the clock
stopped, at 120 by 40 cells. For each of the six sections, the six tabs of a
project, an issue and a session, the text of the screen must be the same.
Each moved screen is also saved as an SVG under the demo's shots folder, so a
person can lay it beside the demo's own screenshots; a plain run saves them
in a temporary folder, and ``DEVORG_UPDATE_SHOTS=1`` writes the committed ones.
"""

from __future__ import annotations

import asyncio
import functools
import html
import importlib.util
import json
import pathlib
import re
import sys
from typing import TYPE_CHECKING, Any

import pytest
from textual.widgets import DataTable, TabbedContent

from dev_org.entries.tui import detail, now_flow, screens
from dev_org.entries.tui.tests import shots as picture_folder
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import World

if TYPE_CHECKING:
    from types import ModuleType

ROOT = pathlib.Path(__file__).resolve().parents[5]
DEMO = ROOT / "docs" / "design" / "tui-demo" / "demo.py"
SIZE = (120, 40)
SECTIONS = ["org", "places", "needs", "follow", "moves", "versions"]
TABS = ["now", "board", "flow", "history", "where", "settings"]
VIEWS = [f"section-{s}" for s in SECTIONS] + [f"project-shop-{t}" for t in TABS] + ["issue", "session"]


def _load_demo() -> ModuleType:
    spec = importlib.util.spec_from_file_location("tui_demo_reference", DEMO)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


#: The width of one character in a Textual screenshot, in the SVG's units.
CELL = 12.2


def _text(svg: str) -> str:
    """The characters of a screenshot, row by row, without colours or fonts."""
    rows: dict[str, list[str]] = {}
    ends: dict[str, float] = {}
    pattern = r'<text [^>]*x="([0-9.]+)" y="([0-9.]+)" textLength="([0-9.]+)"[^>]*>([^<]*)</text>'
    for x, row, length, chars in re.findall(pattern, svg):
        # A run of blanks after a linked number is drawn as no text at all;
        # the gap it leaves is put back as spaces (issue #1440).
        gap = round((float(x) - ends.pop(row, float(x))) / CELL)
        if re.fullmatch(r"#[0-9]+", chars):
            ends[row] = float(x) + float(length)
        rows.setdefault(row, []).append(" " * max(gap, 0) + html.unescape(chars).replace("\xa0", " "))
    return "\n".join("".join(parts).rstrip() for _, parts in sorted(rows.items(), key=lambda r: float(r[0])))


def _group(view: str) -> str:
    """Views that one run of an app walks through in turn."""
    return view.split("-", maxsplit=1)[0]


async def _open(app: Any, group: str, screens: dict[str, Any]) -> dict[str, str]:
    texts: dict[str, str] = {}
    # The clock stops before the app starts: its first tick comes two seconds
    # after mounting, and a loaded machine can take longer than that to start
    # one app, which then shows a world one step ahead of the other.
    app.speed = 0
    async with app.run_test(size=SIZE) as pilot:
        # The tab strip's underline glides to a newly chosen tab. Two apps
        # photographed at different points of that glide differ by a few
        # characters (main failed so on 16 December), so the comparison
        # turns animation off and waits for any already scheduled.
        app.animation_level = "none"
        await pilot.pause()
        if group == "project":
            await app.push_screen(screens["project"]("shop"))
            await pilot.pause()
        for view in (v for v in VIEWS if _group(v) == group):
            if group == "section":
                app.action_go(view.removeprefix("section-"))
            elif group == "project":
                app.screen.query_one("#tabs", TabbedContent).active = view.removeprefix("project-shop-")
            elif view == "issue":
                await app.push_screen(screens["issue"]("shop", 401))
            else:
                first = screens["world"]().sessions[0]
                await app.push_screen(screens["session"](first.project, first.issue))
            await pilot.pause()
            await pilot.pause(0.2)
            # Only text is compared. A cell that keeps its colour under the
            # cursor (issue #1650) splits the row into runs whose blanks the
            # screenshot drops, so both apps are photographed with the old setting.
            for table in app.screen.query(DataTable):
                table.cursor_foreground_priority = "css"
                # Its drawn lines are cached from the earlier setting; turning
                # the stripes over and back makes the table draw them afresh.
                stripes = table.zebra_stripes
                table.zebra_stripes = not stripes
                table.zebra_stripes = stripes
            app.screen.refresh_all()
            await pilot.wait_for_scheduled_animations()
            await pilot.pause()
            svg = app.export_screenshot(title=f"dev-org top: {view}")
            texts[view] = _text(svg)
            if screens.get("svg"):
                (picture_folder.folder() / f"{view}.svg").write_text(svg)
    return texts


#: The demo's names for the five steps, and the core's (issue #1824).
DEMO_STEPS = {
    "queued": "queue",
    "working": "work",
    "checks": "checks",
    "merge queue": "merge",
    "main": "main",
}


def _demo_flows() -> tuple[now_flow.FlowRow, ...]:
    """The demo's started issues, from the flow.json its Now tab draws, as the view's rows."""
    rows = json.loads(DEMO.with_name("flow.json").read_text(encoding="utf-8"))["rows"]
    return tuple(
        now_flow.FlowRow(
            r["issue"],
            r["title"],
            DEMO_STEPS[r["step"]],
            {DEMO_STEPS[k]: v for k, v in r["visits"].items()},
            tuple((DEMO_STEPS[b["from"]], DEMO_STEPS[b["to"]], b["why"], b["times"]) for b in r["backs"]),
            r["since"],
        )
        for r in rows
    )


@functools.cache
def _screens(group: str) -> tuple[dict[str, str], dict[str, str]]:
    """The text of each view in a group, from the demo and from the moved view.

    One run of each app walks a whole group, because starting both apps
    afresh for each of the fourteen views took a third of the view's own
    one-minute test budget.
    """
    demo = _load_demo()
    world = World()
    world.flows = _demo_flows()
    reference = asyncio.run(
        _open(
            demo.DevOrgTop(),
            group,
            {
                "project": demo.ProjectScreen,
                "issue": demo.IssueScreen,
                "session": demo.SessionScreen,
                "world": lambda: demo.W,
            },
        )
    )
    moved = asyncio.run(
        _open(
            DevOrgTop(world),
            group,
            {
                "project": screens.ProjectScreen,
                "issue": detail.IssueScreen,
                "session": detail.SessionScreen,
                "world": lambda: world,
                "svg": True,
            },
        )
    )
    return reference, moved


@pytest.mark.parametrize("view", VIEWS)
def test_the_moved_screen_reads_the_same_as_the_demo(view: str) -> None:
    reference, moved = _screens(_group(view))
    # The Stats tab came after the demo (issue #1449): its own demo,
    # stats_demo.py, is the reference for it, so the strip reads without it
    # and the underline below the strip, which it shifts, is left out. The
    # Quality tab (issue #1668) is read the same way: quality_demo.py is its reference,
    # and so is the Upkeep tab (issue #1839), whose reference is upkeep_demo.py.
    strip = moved[view].replace("HistoryStatsQualityUpkeepWhere", "HistoryWhere")
    *body, keys = _without_underline(strip.replace("HistoryStatsWhere", "HistoryWhere"))
    *demo_body, demo_keys = _without_underline(reference[view])
    assert body == demo_body
    for grouped, demo_words in RENAMED.items():  # a group's keys stand closer than two spaces
        keys = re.sub(grouped, f"  {demo_words}  ", keys)
    shown = [entry for entry in _entries(keys.replace("⏎ open", "  ")) if entry not in ADDED]
    assert set(shown[:-1]) <= set(_entries(demo_keys))  # the last entry may be cut at the edge
    assert "dev-org" in moved[view]


def _without_underline(text: str) -> list[str]:
    """The rows of a screen, less the tab strip's underline."""
    return [row for row in text.splitlines() if not row or row.strip("━╸╺ ")]


def _entries(keys: str) -> list[str]:
    """The entries of a key bar, which stand two spaces apart."""
    return [entry.strip() for entry in re.split(r"\s{2,}", keys) if entry.strip()]


# The only words the moved screens add to the key bar: the keys that scroll a
# table to its last row (issue #1231), and Enter, the section numbers and the
# filters (issue #1232). Tab and Shift+Tab now share one entry. Everything
# else must read as the demo.
ADDED = {"↑↓ row", "Home/End first/last", "PgUp/PgDn screen", "0 clear filters"}
RENAMED = {
    r"tab\s*shift\+tab\s*tables": "tab next table",
    r"tab\s*shift\+tab\s*tabs": "tab next tab",
    r"1\s*2\s*3\s*4\s*5\s*6\s*sections": "",
    r"p\s*P\s*project filter": "",
    r"l\s*L\s*place filter": "",
}
