"""The Coupling trend drawing decoupling: propagation cost per day with its grade lines (issue #5214)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from dev_org.core.quality import deliveries as quality_deliveries
from dev_org.core.quality import measure as quality_measure
from dev_org.core.quality import project_store
from dev_org.tui.quality import coupling_trend
from dev_org.tui.quality import propagation_trend as propagation
from dev_org.tui.quality.screen import QualityTab
from dev_org.tui.tests import shots
from dev_org.tui.tests.test_top_matches_demo import _text
from dev_org.tui.tests.test_tui_quality_jobs import _open, to_view
from dev_org.tui.tests.test_tui_quality_modules import DOC
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

TO_COUPLING_TREND = to_view(coupling_trend.VIEW)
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


async def _shown(*, decouple: bool) -> str:
    view: Any = DevOrgTop(World())
    async with view.run_test(size=SIZE) as pilot:
        await _open(view, pilot)
        await pilot.pause(0.3)
        await view.workers.wait_for_complete()
        await pilot.press(*TO_COUPLING_TREND)
        await pilot.pause()
        if decouple:
            await pilot.press("d")
            await pilot.pause()
        assert view.screen.query_one(QualityTab).view == coupling_trend.VIEW
        svg = view.export_screenshot()
        (shots.scratch() / f"quality-propagation-{Path.cwd().name}-{decouple}.svg").write_text(svg)
        return _text(svg)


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
    return tmp_path


@pytest.mark.usefixtures("kept")
def test_d_on_the_coupling_trend_draws_dev_orgs_propagation_cost_and_back() -> None:
    before, after = asyncio.run(_shown(decouple=False)), asyncio.run(_shown(decouple=True))
    assert "Propagation cost" not in before
    assert "files taking the whole store" in before
    assert "Propagation cost per day on main, now 5.49 % = C" in after
    assert "Grade cuts from the clean profile: A ≤ 3, B ≤ 5, C ≤ 8, D ≤ 12" in after


def test_a_second_project_draws_its_own_history_and_cuts(kept: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Started in a Rust project, the view reads that project's history folder and its profile's cuts."""
    trial = kept / "trial"
    (trial / ".devorg").mkdir(parents=True)
    (trial / "Cargo.toml").write_text('[package]\nname = "trial"\n')
    (trial / ".devorg" / "quality.toml").write_text(TRIAL_PROFILE)
    _write(kept / "projects" / "trial" / "h.jsonl", TRIAL)
    monkeypatch.chdir(trial)
    shown = asyncio.run(_shown(decouple=True))
    assert "now 30.00 % = A" in shown
    assert "A ≤ 35, B ≤ 45, C ≤ 55, D ≤ 65" in shown
    assert "Lowest a project of 8 modules can reach: 12.50 (100 / 8)." in shown
    assert "5.49" not in shown  # none of dev-org's days
