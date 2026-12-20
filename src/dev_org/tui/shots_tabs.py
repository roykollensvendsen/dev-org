"""Pictures of a project's Quality, Stats and Upkeep tabs, for a pull request (issue #2047).

Each tab reads its document from a fixed reader here, never from the
repository or this machine's record, so a picture taken on main and one
taken on a pull request differ only by the change to the view.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from textual.widgets import TabbedContent

from dev_org.tui import screens, stats, upkeep
from dev_org.tui.quality import screen as quality

if TYPE_CHECKING:
    from textual.pilot import Pilot

    from dev_org.tui.top import DevOrgTop

#: The project the tabs are drawn for, from the demo trace.
PROJECT = "shop"
#: The tabs drawn, as ``tab-<name>``, by the id of their pane.
TABS = ("quality", "stats", "upkeep")
#: A trimmed Quality document of 18 Dec 2026, the numbers the approved demo shows.
QUALITY_DOC = Path(__file__).with_name("shots_quality.json")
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


async def read_quality() -> dict[str, Any]:
    """The fixed Quality document."""
    doc: dict[str, Any] = json.loads(QUALITY_DOC.read_text(encoding="utf-8"))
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


async def take(app: DevOrgTop, pilot: Pilot[Any]) -> dict[str, str]:
    """An SVG picture of each tab of :data:`TABS`, keyed ``tab-<name>``."""
    fix_readers(app)
    await app.push_screen(screens.ProjectScreen(PROJECT))
    await pilot.pause()
    wait = max(quality.READ_AFTER_S, stats.READ_AFTER_S, upkeep.READ_AFTER_S) + 0.3
    pictures: dict[str, str] = {}
    for name in TABS:
        app.screen.query_one("#tabs", TabbedContent).active = name
        await pilot.pause(wait)
        app.screen.refresh(layout=True)
        await pilot.wait_for_scheduled_animations()
        await pilot.pause()
        pictures[f"tab-{name}"] = app.export_screenshot(title=f"dev-org top: {PROJECT}, {name}")
    app.pop_screen()
    return pictures
