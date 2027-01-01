"""Pictures of a project's Quality, Stats and Upkeep tabs, for a pull request (issue #2047).

Each tab reads its document from a fixed reader here, never from the
repository or this machine's record, so a picture taken on main and one
taken on a pull request differ only by the change to the view.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from textual.widgets import TabbedContent

from dev_org.entries.tui import screens, stats, upkeep
from dev_org.entries.tui.quality import screen as quality

if TYPE_CHECKING:
    from textual.pilot import Pilot
    from textual.widget import Widget

    from dev_org.entries.tui.top import DevOrgTop

#: The project the tabs are drawn for, from the demo trace.
PROJECT = "shop"
#: The tabs drawn, as ``tab-<name>``, by the id of their pane.
TABS = ("quality", "stats", "upkeep")
#: A trimmed Quality document of 18 Dec 2026, the numbers the approved demo shows.
QUALITY_DOC = Path(__file__).with_name("shots_quality.json")
#: What ``dev-org quality`` measured on a five-file Rust crate on 23 Dec 2026 (issue #3305).
RUST_DOC = Path(__file__).with_name("shots_quality_rust.json")
#: One picture of two Quality tabs: dev-org's own document to the left, that crate's to the right.
#: A pull request shows only pictures that changed, so the two must share one to be seen side by side.
RUST_PICTURE = "tab-quality-rust"
#: A Stats document of sixteen merges in the 24 h before 17 Dec 2026 14.32 UTC, as
#: ``dev-org stats --json`` printed it; kept as a file, because the tabs may not import a command.
STATS_DOC = Path(__file__).with_name("shots_stats.json")

_JOBS: list[dict[str, Any]] = [
    {
        "job": "board-loop",
        "trigger": "every 5 min",
        "last": "2 min ago",
        "runs_24h": 288,
        "did": "3 issues moved",
    },
    {"job": "night-watch", "trigger": "02.00", "last": "12 h ago", "runs_24h": 1, "did": "2 PRs merged"},
    {"job": "backup", "trigger": "every hour", "last": "5 h ago", "runs_24h": 19, "did": "failed: disk full"},
    {"job": "split-check", "trigger": "every day", "last": None, "runs_24h": None, "did": "no record"},
]
_STATES = ("ok", "ok", "bad", "unseen")
#: The longest a tab may take to show its document; a busy machine can need seconds.
READ_LIMIT_S = 20.0
#: The width and height an exported picture names in its first line.
_VIEW_BOX = re.compile(r'viewBox="0 0 ([0-9.]+) ([0-9.]+)"')
#: How often a tab is looked at while it reads.
_LOOK_S = 0.05


async def read_quality() -> dict[str, Any]:
    """The fixed Quality document."""
    doc: dict[str, Any] = json.loads(QUALITY_DOC.read_text(encoding="utf-8"))
    return doc


async def read_rust_quality() -> dict[str, Any]:
    """The fixed Quality document of a Rust crate."""
    doc: dict[str, Any] = json.loads(RUST_DOC.read_text(encoding="utf-8"))
    return doc


async def read_stats(_window: str) -> dict[str, object]:
    """The fixed Stats document, whatever window is asked for."""
    doc: dict[str, object] = json.loads(STATS_DOC.read_text(encoding="utf-8"))
    return doc


async def read_upkeep() -> dict[str, Any]:
    """A fixed Upkeep document: two jobs that ran well, one that failed, one never seen."""
    jobs = [{**job, "state": state, "recent": []} for job, state in zip(_JOBS, _STATES, strict=True)]
    return {"jobs": jobs}


def fix_readers(top: DevOrgTop) -> None:
    """Point the view's tabs at the fixed readers before a project screen opens."""
    app: Any = top  # the project screen looks the readers up by name on its app
    app.quality_reader = read_quality
    app.stats_reader = read_stats
    app.upkeep_reader = read_upkeep


def _has_read(pane: Widget) -> bool:
    """Whether the tab in ``pane`` holds its document and reads nothing more."""
    widgets = list(pane.query("*"))
    got = any(getattr(widget, "doc", None) or getattr(widget, "docs", None) for widget in widgets)
    return got and not any(getattr(widget, "reading", False) for widget in widgets)


async def _wait_for_read(app: DevOrgTop, pilot: Pilot[Any], name: str) -> None:
    """Wait until the tab ``name`` shows its document, not a fixed time a busy machine may overrun."""
    pane = app.screen.query_one(f"#{name}")
    loop = asyncio.get_running_loop()
    deadline = loop.time() + READ_LIMIT_S
    while not _has_read(pane) and loop.time() < deadline:
        await pilot.pause(_LOOK_S)


async def take(app: DevOrgTop, pilot: Pilot[Any]) -> dict[str, str]:
    """An SVG picture of each tab of :data:`TABS`, keyed ``tab-<name>``, and the Rust crate's Quality tab."""
    fix_readers(app)
    pictures = await _draw(app, pilot, TABS)
    top: Any = app
    top.quality_reader = read_rust_quality
    rust = await _draw(app, pilot, ("quality",))
    pictures[RUST_PICTURE] = side_by_side(pictures["tab-quality"], rust["tab-quality"])
    return pictures


def side_by_side(left: str, right: str) -> str:
    """Two SVG pictures of one size as a single SVG, ``left`` first."""
    [(wide, high)] = _VIEW_BOX.findall(left)
    width, height = float(wide), float(high)
    size = f'width="{width}" height="{height}"'
    placed = [svg.replace("<svg ", f'<svg x="{x}" {size} ', 1) for x, svg in ((0, left), (width, right))]
    outer = f'<svg viewBox="0 0 {2 * width} {height}" xmlns="http://www.w3.org/2000/svg">'
    return "\n".join([outer, *placed, "</svg>"])


async def _draw(app: DevOrgTop, pilot: Pilot[Any], names: tuple[str, ...]) -> dict[str, str]:
    """An SVG picture of each named tab of a project screen opened for it."""
    await app.push_screen(screens.ProjectScreen(PROJECT))
    await pilot.pause()
    wait = max(quality.READ_AFTER_S, stats.READ_AFTER_S, upkeep.READ_AFTER_S) + 0.3
    pictures: dict[str, str] = {}
    for name in names:
        app.screen.query_one("#tabs", TabbedContent).active = name
        await pilot.pause(wait)
        await _wait_for_read(app, pilot, name)
        app.screen.refresh(layout=True)
        await pilot.wait_for_scheduled_animations()
        await pilot.pause()
        pictures[f"tab-{name}"] = app.export_screenshot(title=f"dev-org top: {PROJECT}, {name}")
    app.pop_screen()
    return pictures
