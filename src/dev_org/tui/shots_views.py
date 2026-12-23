"""The sub-views of a project's tabs that a pull request's pictures cover (issue #3395).

A tab such as Quality holds several sub-views, and each gets a picture of its
own. This module names them, steps a tab through them, and says which code
draws each and which approved demo it was built to, so that the pull request
comment can show a sub-view whose code changed beside its demo.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from dev_org.tui import stats
from dev_org.tui.quality.screen import LAYERS, QualityTab

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator

    from textual.widget import Widget

#: The file beside the pictures that holds :func:`manifest`.
MANIFEST = "views.json"
#: The approved demo of the Quality tab, from the top of the checkout.
QUALITY_DEMO = "docs/design/tui-demo/quality_demo.py"
#: Where the view's code lies, from the top of the checkout.
_CODE = "src/dev_org/tui/"
#: The file that draws each Quality sub-view and no other. Code the sub-views
#: share is left out: a change there shows as a difference between the pictures.
QUALITY_FILES = {
    "Summary": "quality/rows.py",
    "Hotspots": "quality/hotspots.py",
    "Coupling hotspots": "quality/coupling.py",
    "Modules": "quality/modules.py",
    LAYERS: "quality/layers.py",
    "Responsibility": "quality/jobs.py",
    "Coverage": "quality/coverage.py",
    "Ratchet & trend": "quality/trend.py",
    "Coupling trend": "quality/coupling_trend.py",
}
#: The same for the Stats charts; the charts not named here share their files.
STATS_FILES = {"Time in checks": "stats_checks_chart.py"}


def picture_name(tab: str, title: str, first: str) -> str:
    """The picture of sub-view ``title``: ``tab-quality-hotspots``, and ``tab-quality`` for the first."""
    if title == first:
        return f"tab-{tab}"
    return f"tab-{tab}-" + "-".join(re.findall(r"[a-z0-9]+", title.lower()))


def quality_name(title: str) -> str:
    """The picture of a Quality sub-view, by the title the tab and its demo both use."""
    return picture_name("quality", title, QualityTab.BUILT[0])


def stats_name(title: str) -> str:
    """The picture of a Stats chart, by its title."""
    return picture_name("stats", title, stats.CHARTS[0])


def names(tab: str) -> list[str]:
    """The pictures of one tab: its first view, then each other sub-view in the tab's order."""
    if tab == "quality":
        return [quality_name(title) for title in QualityTab.BUILT]
    if tab == "stats":
        return [stats_name(title) for title in stats.CHARTS]
    return [f"tab-{tab}"]


def _steps(pane: Widget, tab: str) -> Iterator[None]:
    """Move the tab one sub-view on each time it is asked, the way its own keys do."""
    for _ in names(tab)[1:]:
        if tab == "quality":
            pane.query_one(QualityTab).action_view(1)
        else:
            pane.query_one(stats.StatsTab).action_chart_step(1)
        yield


async def take(pane: Widget, tab: str, shoot: Callable[[], Awaitable[str]]) -> dict[str, str]:
    """The picture ``shoot`` takes of each sub-view after the tab's first, by name."""
    pictures: dict[str, str] = {}
    for name, _ in zip(names(tab)[1:], _steps(pane, tab), strict=True):
        pictures[name] = await shoot()
    return pictures


def manifest() -> dict[str, dict[str, Any]]:
    """For each picture of a sub-view: the files that draw it alone, and its approved demo."""
    quality: dict[str, dict[str, Any]] = {
        quality_name(title): {
            "files": [_CODE + QUALITY_FILES[title]] if title in QUALITY_FILES else [],
            "demo": QUALITY_DEMO,
        }
        for title in QualityTab.BUILT
    }
    charts = {stats_name(title): {"files": [_CODE + file]} for title, file in STATS_FILES.items()}
    return {**quality, **charts}
