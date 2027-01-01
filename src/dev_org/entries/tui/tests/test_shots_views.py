"""The pictures on a pull request show every Quality view, beside the approved demo's (issue #3395).

On 23.12 PR #3345 added the Complexity view, and its pictures said no screen
changed: they covered only each tab's first view.
"""

from __future__ import annotations

import functools
import json
from typing import TYPE_CHECKING, Any

from rich.console import Console

from dev_org.entries.tui import shots, shots_demo, shots_views
from dev_org.entries.tui.quality import complexity as quality_complexity
from dev_org.entries.tui.quality import coupling_trend, propagation_trend
from dev_org.entries.tui.quality import screen as quality_screen
from dev_org.entries.tui.quality.screen import QualityTab

if TYPE_CHECKING:
    import pytest


_DRAW_VIEWS = shots_views.take_pictures


# The tab reads its document this late, as on a busy CI runner (PR #5333, 28.12).
_SLOW_READ_S = 0.6


@functools.cache
def _views() -> dict[str, str]:
    """The views drawn once for the tests, as on a slow machine: each drawing costs seconds."""
    before = quality_screen.READ_AFTER_S
    quality_screen.READ_AFTER_S = _SLOW_READ_S
    try:
        return _DRAW_VIEWS()
    finally:
        quality_screen.READ_AFTER_S = before


async def _none(*_args: Any) -> dict[str, str]:
    return {}


def test_the_pr_pictures_hold_every_quality_view_and_the_demos_views(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shots, "_take", _none)
    monkeypatch.setattr(shots, "take_tabs", lambda _world=None: {})
    monkeypatch.setattr(shots_views, "take_pictures", _views)
    names = set(shots.take())
    views = {shots_views.picture(view) for view in (*QualityTab.BUILT, shots_views.DECOUPLING)}
    assert views <= names
    assert {"quality-complexity", "quality-sub-levels", "quality-coupling-trend"} <= views
    demos = {name for name in names if name.startswith(shots_demo.PREFIX)}
    assert {shots_demo.name("Complexity"), shots_demo.name("Summary")} <= demos
    assert {name.removeprefix(shots_demo.PREFIX) for name in demos} <= views


def test_the_pr_pictures_show_decoupling_beside_the_drafts_picture() -> None:
    """Issue #5214: the chart 'd' opens is pictured on the draft's numbers, beside the draft's own shot."""
    pictures = _views()
    before = shots.screen_text(pictures[shots_views.picture(coupling_trend.VIEW)])
    after = shots.screen_text(pictures[shots_views.picture(shots_views.DECOUPLING)])
    draft = shots.screen_text((shots_demo.DEMO.parent / shots_demo.DECOUPLING_SHOT).read_text())
    assert "Propagation cost" not in before
    for told in (
        "dev-org: propagation cost per day on main, now 5.49 % = C",
        "├431 modules",
        "Grade cuts from the clean profile: A ≤ 3, B ≤ 5, C ≤ 8, D ≤ 12, E above.",
        "Lowest a project of 431 modules can reach: 0.23 (100 / 431).",
        "d decoupling",
    ):
        assert told in after
        assert told in draft
    assert "d decoupling" in before
    assert "d decoupling" not in shots.screen_text(pictures["quality-summary"])


def _chart_lines(text: str) -> tuple[str, str]:
    """The chart's title, up to its grade, and the floor's label, from a screen's text."""
    title = next(line for line in text.splitlines() if "propagation cost per day on main" in line)
    floor = next(line for line in text.splitlines() if " modules─" in line)
    return title.strip().split(" (")[0], floor.split("├")[-1].strip().split("─")[0]


def test_the_real_chart_names_its_project_and_floor_as_each_draft_does() -> None:
    """Issue #5301: for dev-org and the Rust trial, the title and the floor's label read as in the draft."""
    doc = json.loads(shots_views.DRAFT_DOC.read_text(encoding="utf-8"))
    folder = shots_demo.DEMO.parent / shots_demo.DECOUPLING_SHOT.parent
    for project in doc["propagation"]:
        slug = project["project"].lower().replace(" ", "-")
        draft = shots.screen_text((folder / f"draft-decoupling-{slug}.svg").read_text())
        body = propagation_trend.body(shots_views.decoupling_doc(project), shots_views.SIZE[0], 30)
        console = Console(width=shots_views.SIZE[0], record=True, color_system=None)
        console.print(body)
        real = console.export_text()
        assert _chart_lines(real) == _chart_lines(draft)
        assert _chart_lines(real)[1] == f"{project['modules']} modules"


def test_a_change_to_one_views_code_changes_that_views_picture_only(monkeypatch: pytest.MonkeyPatch) -> None:
    before = _views()
    monkeypatch.setattr(quality_complexity, "place", lambda _func: "changed/by/the/pull/request.py")
    after = shots_views.take_pictures()
    changed = [name for name in after if before.get(name) != after[name]]
    assert changed == [shots_views.picture(quality_complexity.VIEW)]
    assert "changed/by/the/pull/request.py" in shots.screen_text(after["quality-complexity"])


def test_a_checkout_without_the_demo_draws_no_demo_pictures(tmp_path: Any) -> None:
    assert shots_demo.take(tmp_path / "missing.py") == {}


def test_every_view_is_pictured_after_its_document_is_read_on_a_slow_machine() -> None:
    """On 28.12 PR #5333 went red: the Summary was pictured before the tab had read its document.

    A busy CI runner reads the document later than the fixed pause the pictures waited,
    so one drawing showed 'Measuring the code...' and the next the grades.
    """
    summary = shots.screen_text(_views()[shots_views.picture("Summary")])
    assert "Measuring the code" not in summary
