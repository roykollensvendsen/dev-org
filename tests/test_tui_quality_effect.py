"""The Quality tab's Summary shows what decoupling did for deliveries (issue #3885)."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

from textual.app import App

from dev_org.tui.quality import effect
from dev_org.tui.quality.screen import QualityTab

if TYPE_CHECKING:
    from textual.app import ComposeResult

BLOCK: dict[str, Any] = {
    "last_7_days": {
        "modules_per_merged_delivery": {"value": 2, "deliveries": 14},
        "first_ci_red_share": {"value": 0.25, "deliveries": 16},
        "attempts_per_merged_issue": {"value": 1.5, "deliveries": 1},
    },
    "7_days_before": {
        "modules_per_merged_delivery": {"value": None, "deliveries": 0},
        "first_ci_red_share": {"value": 0.4, "deliveries": 10},
        "attempts_per_merged_issue": {"value": 2, "deliveries": 11},
    },
}
DOC: dict[str, Any] = {
    "system": {"grade": "B", "grades": {"coupling": "C"}, "instability": 0.5},
    "layers": [],
    "modules": [],
    "delivery_effect": BLOCK,
}


class _Host(App[None]):
    def compose(self) -> ComposeResult:
        async def reader() -> dict[str, Any]:
            return DOC

        yield QualityTab(reader)

    def on_mount(self) -> None:
        self.query_one(QualityTab).shown()


def _summary_lines() -> list[str]:
    """The line under the Summary, as the tab draws it from the document."""
    drawn: list[str] = []

    async def go() -> None:
        async with _Host().run_test(size=(160, 40)) as pilot:
            tab = pilot.app.query_one(QualityTab)
            deadline = time.monotonic() + 30
            while not tab.doc:
                assert time.monotonic() < deadline, "the tab never read its document"
                await pilot.pause(0.05)
            await pilot.pause()
            drawn.extend(str(tab.query_one("#quality_why").render()).splitlines())

    asyncio.run(go())
    return drawn


def _line(lines: list[str], name: str) -> str:
    return next(line for line in lines if name in line)


def test_the_summary_shows_each_effect_for_this_week_and_last() -> None:
    lines = _summary_lines()
    modules = _line(lines, "modules per merged delivery")
    assert "this week 2 (14 deliveries)" in " ".join(modules.split())
    red = " ".join(_line(lines, "first CI red").split())
    assert "this week 25% (16 deliveries)" in red
    assert "last week 40% (10 deliveries)" in red
    attempts = " ".join(_line(lines, "attempts per merged issue").split())
    assert "this week 1.5 (1 delivery)" in attempts
    assert "last week 2 (11 deliveries)" in attempts


def test_a_week_without_deliveries_shows_no_data_never_zero() -> None:
    modules = " ".join(_line(_summary_lines(), "modules per merged delivery").split())
    assert "last week - (0 deliveries)" in modules
    assert effect.value("first_ci_red_share", {"value": None, "deliveries": 0}) == "-"
    assert effect.value("first_ci_red_share", None) == "-"
    assert effect.value("first_ci_red_share", {"value": 0.0, "deliveries": 3}) == "0%"


def test_a_document_without_the_block_draws_no_effect_lines() -> None:
    assert not effect.lines({"system": {}}).plain


def test_a_wide_week_still_leaves_a_gap_before_the_next() -> None:
    wide = {"value": 1, "deliveries": 9999}
    block = {week: {"first_ci_red_share": wide} for week, _ in effect.WEEKS}
    drawn = effect.lines({"delivery_effect": block}).plain
    line = _line(drawn.splitlines(), "first CI red")
    gap = line.split("deliveries)", 1)[1].split("last week", 1)[0]
    assert len(gap) >= 2
    assert not gap.strip()
