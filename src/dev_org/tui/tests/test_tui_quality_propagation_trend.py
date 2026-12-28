"""The Coupling trend drawing decoupling: propagation cost per day with its grade lines (issue #5214)."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

import pytest
from rich.console import Console
from textual.app import App, ComposeResult

from dev_org.core.quality import deliveries as quality_deliveries
from dev_org.core.quality import delivery_effect as quality_delivery_effect
from dev_org.core.quality import measure as quality_measure
from dev_org.core.quality import project_store
from dev_org.follow import module_work
from dev_org.tui.quality import coupling_trend, screen
from dev_org.tui.quality import propagation_trend as propagation
from dev_org.tui.quality.screen import READ_AFTER_S, QualityTab
from dev_org.tui.tests import shots
from dev_org.tui.tests.test_top_matches_demo import _text
from dev_org.tui.tests.test_tui_quality_modules import DOC

if TYPE_CHECKING:
    from pathlib import Path

SIZE = (160, 44)


def _day(day: str, cost: float, modules: int) -> dict[str, Any]:
    return {
        "commit": f"c{day[-2:]}000000",
        "measured_at": f"{day}T12:00:00+00:00",
        "profile": {"name": "clean", "version": 1},
        "system": {"propagation_cost": cost, "modules": modules, "whole_store": []},
    }


#: dev-org's days: a day before the cost was measured, then 9.84, 6.53 and 5.49, graded C by the default cuts.
DEV_ORG = [
    {"measured_at": "2026-12-24T12:00:00+00:00", "system": {"modules": 420}},
    _day("2026-12-25", 9.84, 425),
    _day("2026-12-26", 6.53, 428),
    _day("2026-12-27", 5.49, 431),
]
#: A small Rust project, with cuts of its own: 30 at 8 modules is A for it, F-like E by the default cuts.
TRIAL = [_day("2026-12-25", 40.0, 8), _day("2026-12-26", 30.0, 8)]
TRIAL_PROFILE = "[quality.cuts]\npropagation = [35, 45, 55, 65]\n"


def _write(path: Path, history: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(rec) + "\n" for rec in history))
    return path


def test_the_grade_follows_the_cuts_and_past_the_last_is_e() -> None:
    cuts = propagation.DEFAULT_CUTS
    assert [propagation.grade_of(cost, cuts) for cost in (2.0, 3.0, 4.9, 5.49, 11.9, 12.5)] == list("AABCDE")


def test_the_view_draws_propagation_cost_with_a_labelled_line_at_each_cut() -> None:
    """The chart names today's value and grade; the side table and the lines under it give the rest."""
    doc = {"history": DEV_ORG, "propagation_cuts": (3.0, 5.0, 8.0, 12.0)}
    console = Console(width=120, record=True, color_system=None)
    console.print(propagation.body(doc, 120, 30))
    text = console.export_text()
    assert "Propagation cost per day on main, now 5.49 % = C" in text
    assert all(day in text for day in ("25.12", "26.12", "27.12"))
    assert "24.12" not in text  # a day that did not measure the cost draws no point
    rows = [" ".join(line.split()) for line in text.splitlines()]
    assert "propagation cost, % 5.49 C ↓ 9.84" in rows
    assert "Grade cuts from the clean profile: A ≤ 3, B ≤ 5, C ≤ 8, D ≤ 12, E above." in text
    assert "Lowest a project of 431 modules can reach: 0.23 (100 / 431)." in text
    chart = propagation.chart(propagation.days(DEV_ORG), (3.0, 5.0, 8.0, 12.0), (120, 25)).plain
    assert all(letter in chart for letter in "ABCD")


def test_the_title_names_the_project_and_the_floor_is_a_labelled_line() -> None:
    """Issue #5301: the title says whose numbers these are, and the floor is drawn, not only told."""
    cuts = propagation.DEFAULT_CUTS
    named = propagation.chart(propagation.days(DEV_ORG), cuts, (120, 25), "dev-org").plain
    assert "dev-org: propagation cost per day on main, now 5.49 % = C" in named
    assert "431 modules" in named
    small = propagation.chart(propagation.days(TRIAL), cuts, (120, 25), "trial").plain
    assert "8 modules" in small
    assert propagation.levels(cuts, 8)[-1][:2] == ("8 modules", 12.5)
    assert propagation.levels(cuts, None) == propagation.levels(cuts)
    assert len(propagation.levels(cuts)) == len(cuts)


def test_each_project_brings_its_own_cuts_and_one_without_a_profile_the_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #5214: the grade lines come from the shown project's profile, never from another project's."""
    own, plain = tmp_path / "own", tmp_path / "plain"
    for root in (own, plain):
        (root / ".devorg").mkdir(parents=True)
        (root / "Cargo.toml").write_text(f'[package]\nname = "{root.name}"\n')
    (own / ".devorg" / "quality.toml").write_text(TRIAL_PROFILE)
    monkeypatch.chdir(own)
    assert screen.read_cuts() == (35.0, 45.0, 55.0, 65.0)
    monkeypatch.chdir(plain)
    assert screen.read_cuts() == propagation.DEFAULT_CUTS


def test_a_profile_that_cannot_be_read_draws_the_default_cuts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A broken profile leaves the chart its default grade lines rather than an empty tab (issue #5214)."""
    (tmp_path / ".devorg").mkdir()
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "broken"\n')
    (tmp_path / ".devorg" / "quality.toml").write_text("[quality.cuts\npropagation = [1,\n")
    monkeypatch.chdir(tmp_path)
    assert screen.read_cuts() == propagation.DEFAULT_CUTS


class _Holder(App[None]):
    """The Quality tab alone, reading the kept document and history as the real tab does."""

    def compose(self) -> ComposeResult:
        yield QualityTab()


async def _read(app: App[None], tab: QualityTab, pilot: Any) -> None:
    """The tab comes into view and reads the shown project's document, as it does on screen."""
    tab.doc = {}
    tab.shown()
    await pilot.pause(READ_AFTER_S * 2)
    await app.workers.wait_for_complete([job for job in app.workers if job.group == "quality"])
    await pilot.pause()


def _shot(app: App[None], name: str) -> str:
    """The screen's text, its picture kept for the pull request's before and after."""
    svg = app.export_screenshot()
    (shots.scratch() / f"quality-propagation-{name}.svg").write_text(svg)
    return _text(svg)


async def _shown(trial: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str, str]:
    """dev-org's Coupling trend before and after 'd', then the same view switched to ``trial``.

    The tab is held alone, read once per project, rather than in the whole view: the whole
    view took 35 s a start on a loaded machine, past the view's time ceiling (issue #2446).
    """
    app = _Holder()
    async with app.run_test(size=SIZE) as pilot:
        tab = app.query_one(QualityTab)
        await _read(app, tab, pilot)
        tab.action_view(QualityTab.BUILT.index(coupling_trend.VIEW))
        tab.focus()
        await pilot.pause()
        before = _shot(app, "dev-org-before")
        await pilot.press("d")
        await pilot.pause()
        after = _shot(app, "dev-org-after")
        monkeypatch.chdir(trial)
        await _read(app, tab, pilot)
        assert tab.view == coupling_trend.VIEW
        return before, after, _shot(app, "trial-after")


@pytest.fixture
def kept(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """dev-org's history and each Rust project's own history folder, under ``tmp_path``."""
    monkeypatch.setattr(
        quality_measure, "history_file", lambda: _write(tmp_path / "dev-org" / "h.jsonl", DEV_ORG)
    )
    monkeypatch.setattr(
        project_store, "history_file", lambda root: tmp_path / "projects" / root.name / "h.jsonl"
    )
    monkeypatch.setattr(quality_measure, "latest", lambda _root, _folder=None: dict(DOC))
    monkeypatch.setattr(quality_deliveries, "recent", dict)
    monkeypatch.setattr(module_work, "read", dict)  # who works on each module asks GitHub
    # What decoupling did for deliveries reads the real trace, some 19 s (issue #5229).
    monkeypatch.setattr(quality_delivery_effect, "recent", dict)
    return tmp_path


def test_d_draws_propagation_cost_and_a_second_project_its_own(
    kept: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """'d' draws dev-org's cost and cuts; switched to a Rust project, its own history folder and cuts."""
    trial = kept / "trial"
    (trial / ".devorg").mkdir(parents=True)
    (trial / "Cargo.toml").write_text('[package]\nname = "trial"\n')
    (trial / ".devorg" / "quality.toml").write_text(TRIAL_PROFILE)
    _write(kept / "projects" / "trial" / "h.jsonl", TRIAL)
    before, after, shown = asyncio.run(_shown(trial, monkeypatch))
    assert "Propagation cost" not in before
    assert "files taking the whole store" in before
    assert "dev-org: propagation cost per day on main, now 5.49 % = C" in after
    assert "431 modules" in after
    assert "Grade cuts from the clean profile: A ≤ 3, B ≤ 5, C ≤ 8, D ≤ 12" in after
    assert "trial: propagation cost per day on main, now 30.00 % = A" in shown
    assert "8 modules─" in shown
    assert "A ≤ 35, B ≤ 45, C ≤ 55, D ≤ 65" in shown
    assert "Lowest a project of 8 modules can reach: 12.50 (100 / 8)." in shown
    assert "5.49" not in shown  # none of dev-org's days
