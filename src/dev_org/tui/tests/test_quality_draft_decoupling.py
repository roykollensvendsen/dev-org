"""The Quality draft's Coupling trend drawing decoupling for two projects (issue #5213).

The draft shows propagation cost per day with a level line at each grade cut of
the project's profile, today's value and grade beside it, and the lowest cost a
project of its size can reach. ``DEVORG_UPDATE_SHOTS=1`` writes the pictures
under ``docs/design/tui-demo/shots/quality/``, named ``draft-decoupling-*.svg``.
"""

from __future__ import annotations

import asyncio
import sys
from typing import TYPE_CHECKING

import pytest

from dev_org.tui.tests import shots
from dev_org.tui.tests.test_quality_matches_demo import (
    DEMO_DIR,
    DRAFT,
    DRAFT_MEASURED,
    SIZE,
    _load_demo,
    _region_text,
    _shoot,
)

if TYPE_CHECKING:
    import pathlib
    from types import ModuleType


@pytest.fixture
def draft(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """The draft, loaded so that its numbers and its import path end with the test."""
    monkeypatch.setenv("DEVORG_QUALITY_JSON", str(DRAFT_MEASURED))
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.delitem(sys.modules, "quality_demo", raising=False)
    return _load_demo("quality_draft_decoupling", DRAFT)


def _folder() -> pathlib.Path:
    target = DEMO_DIR / "shots" / "quality" if shots.updating() else shots.scratch() / "quality-draft"
    target.mkdir(parents=True, exist_ok=True)
    return target


async def _decoupling(draft: ModuleType, presses: int) -> list[str]:
    """The Coupling trend switched to decoupling, ``presses`` projects on, as its rows read."""
    app = draft.Draft()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        app.action_view([key for key, _ in draft.qd.VIEWS].index("ctrend"))
        await pilot.press("d")
        for _ in range(presses):
            await pilot.press("p")
        name = app.d["propagation"][presses]["project"].lower().replace(" ", "-")
        svg = await _shoot(app, pilot, "ctrend")
        (_folder() / f"draft-decoupling-{name}.svg").write_text(svg)
        return _region_text(svg, app.query_one(draft.qd.Quality).region)


def test_the_grade_letters_follow_the_profiles_cuts(draft: ModuleType) -> None:
    cuts = [3.0, 5.0, 8.0, 12.0]
    assert [draft.grade_of(c, cuts) for c in (3.0, 4.9, 5.49, 12.0, 55.56)] == ["A", "B", "C", "D", "E"]
    assert draft.floor_of({"modules": 3}) == pytest.approx(33.33, abs=0.01)


def test_the_draft_draws_dev_orgs_cost_with_its_grade_lines(draft: ModuleType) -> None:
    text = "\n".join(asyncio.run(_decoupling(draft, 0)))
    assert "dev-org: propagation cost per day on main, now 5.49 % = C" in text
    assert "A ≤ 3, B ≤ 5, C ≤ 8, D ≤ 12, E above" in text
    assert "25.12" in text
    assert "27.12" in text


def test_the_draft_draws_a_second_project_with_its_size_floor(draft: ModuleType) -> None:
    text = "\n".join(asyncio.run(_decoupling(draft, 1)))
    assert "Rust trial: propagation cost per day on main, now 55.56 % = E (made-up days)" in text
    assert "Lowest a project of 3 modules can reach: 33.33 (100 / 3)." in text
    assert "set by its size, not by bad coupling" in text


def test_both_projects_shots_are_kept_in_the_drafts_shots() -> None:
    folder = DEMO_DIR / "shots" / "quality"
    for name in ("dev-org", "rust-trial"):
        assert (folder / f"draft-decoupling-{name}.svg").read_text().startswith("<svg")
    readme = (DEMO_DIR / "README.md").read_text()
    assert "shots/quality/draft-decoupling-dev-org.svg" in readme
    assert "shots/quality/draft-decoupling-rust-trial.svg" in readme
