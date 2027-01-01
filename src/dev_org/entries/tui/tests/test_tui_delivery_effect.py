"""The Quality tab shows what decoupling did for deliveries (issue #4190)."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

from rich.console import Console
from textual.app import App, ComposeResult
from textual.widgets import Static

from dev_org.core.observe.quality.quality import deliveries as quality_deliveries
from dev_org.core.observe.quality.quality import delivery_effect as core_effect
from dev_org.entries.tui.quality import effect
from dev_org.entries.tui.quality import screen as quality_tab
from dev_org.entries.tui.quality.screen import QualityTab
from dev_org.entries.tui.tests.test_top_key_speed import LIMIT
from dev_org.service.journal.follow import module_work

if TYPE_CHECKING:
    import pytest

DASH = "\u2013"
EFFECT = {
    "last_7_days": {
        "modules_per_merged_delivery": {"value": 2, "deliveries": 12},
        "first_ci_red_share": {"value": 0.25, "deliveries": 8},
        "attempts_per_merged_issue": {"value": 1.5, "deliveries": 12},
    },
    "7_days_before": {
        "modules_per_merged_delivery": {"value": None, "deliveries": 0},
        "first_ci_red_share": {"value": None, "deliveries": 0},
        "attempts_per_merged_issue": {"value": None, "deliveries": 0},
    },
}
DOC = {
    "system": {"grade": "B", "grades": {"coupling": "B"}, "lines": 10},
    "layers": [{"layer": "core", "grade": "B", "grades": {}, "lines": 10}],
    "modules": [],
    "source_root": "src/dev_org",
}


def _text(doc: dict[str, Any]) -> list[str]:
    console = Console(width=120, record=True, color_system=None)
    console.print(effect.table(doc))
    return [line.rstrip() for line in console.export_text().splitlines()]


def test_each_value_shows_with_the_deliveries_it_is_read_from() -> None:
    lines = _text({"delivery_effect": EFFECT})
    assert "this week" in lines[1]
    assert "last week" in lines[1]
    assert lines[2].split() == ["modules", "per", "merged", "delivery", "2", "from", "12", DASH, "from", "0"]
    assert lines[3].split() == ["first", "CI", "run", "red", "25%", "from", "8", DASH, "from", "0"]
    assert lines[4].split() == ["attempts", "per", "merged", "issue", "1.5", "from", "12", DASH, "from", "0"]


def test_a_week_without_deliveries_shows_a_dash_never_zero() -> None:
    lines = _text({"delivery_effect": core_effect.delivery_effect([], lambda _f: None, 1e9)})
    for line in lines[2:5]:
        assert line.split()[-6:] == [DASH, "from", "0", DASH, "from", "0"]
    assert effect.table({}) is None


def test_a_measured_zero_shows_as_zero_and_only_a_missing_value_as_a_dash() -> None:
    """A week whose deliveries had no red first run reads 0%, unlike a week with none."""
    assert effect.number("first_ci_red_share", 0) == "0%"
    assert effect.number("modules_per_merged_delivery", 0) == "0"
    assert effect.number("first_ci_red_share", None) == DASH
    measured = effect.cell("first_ci_red_share", {"value": 0, "deliveries": 5})
    assert measured.plain.split() == ["0%", "from", "5"]
    assert effect.cell("first_ci_red_share", None).plain.split() == [DASH, "from", "0"]


def _host(monkeypatch: pytest.MonkeyPatch, read: dict[str, Any] = EFFECT) -> App[None]:
    async def kept() -> dict[str, Any]:
        return dict(DOC)

    monkeypatch.setattr(quality_tab, "read_quality", kept)
    monkeypatch.setattr(quality_tab, "dev_orgs_own", lambda _doc: True)
    monkeypatch.setattr(quality_tab, "read_history", list)
    monkeypatch.setattr(quality_deliveries, "recent", dict)
    monkeypatch.setattr(core_effect, "recent", lambda: read)
    monkeypatch.setattr(module_work, "read", dict)

    class Host(App[None]):
        def compose(self) -> ComposeResult:
            yield QualityTab()

    return Host()


def test_the_summary_shows_the_effect_and_opening_stays_quick(monkeypatch: pytest.MonkeyPatch) -> None:
    # Processor time, best of three rounds, as test_top_key_speed counts it:
    # the wall clock on a loaded machine measured the load, 0.42 s beside other tests.
    results = [asyncio.run(_open(_host(monkeypatch))) for _ in range(3)]
    took = min(result[0] for result in results)
    _, drawn, on_other_view = results[-1]
    assert took < LIMIT
    assert "first CI run red" in drawn
    assert "25%" in drawn
    assert not on_other_view


async def _open(host: App[None]) -> tuple[float, str, bool]:
    """Open the tab once: its processor time, the effect drawn, and whether another view shows it."""
    async with host.run_test(size=(120, 40)) as pilot:
        tab = host.query_one(QualityTab)
        began = time.process_time()
        tab.shown()
        await pilot.pause()
        took = time.process_time() - began
        box = tab.query_one("#quality_effect", Static)
        await _until_shown(pilot, box)
        drawn = box.display and "\n".join(_text(tab.doc))
        tab.action_view(1)
        await pilot.pause()
        return took, str(drawn), box.display


def test_the_tab_itself_draws_a_dash_for_a_week_without_deliveries(monkeypatch: pytest.MonkeyPatch) -> None:
    empty = core_effect.delivery_effect([], lambda _f: None, 1e9)
    lines = asyncio.run(_drawn(_host(monkeypatch, empty)))
    for line in lines[2:5]:
        assert line.split()[-6:] == [DASH, "from", "0", DASH, "from", "0"]


def test_the_tab_waits_for_a_slow_trace_before_it_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    # On a loaded CI runner the read starts late and its threads run slowly;
    # the test must wait for the box, not for workers that may not exist yet.
    empty = core_effect.delivery_effect([], lambda _f: None, 1e9)
    host = _host(monkeypatch, empty)
    monkeypatch.setattr(quality_tab, "READ_AFTER_S", 0.3)

    def slow() -> dict[str, Any]:
        time.sleep(0.3)
        return empty

    monkeypatch.setattr(core_effect, "recent", slow)
    lines = asyncio.run(_drawn(host))
    assert lines[2].split()[-6:] == [DASH, "from", "0", DASH, "from", "0"]


async def _until_shown(pilot: Any, box: Static) -> None:
    """Wait until the effect box shows, at most 10 s.

    The tab starts its read a timer's delay after it is shown, so right after
    ``shown()`` no worker exists yet and ``workers.wait_for_complete()``
    returns at once; one pause is then too short on a loaded runner.
    """
    deadline = time.monotonic() + 10
    while not box.display and time.monotonic() < deadline:
        await pilot.pause(0.05)


async def _drawn(host: App[None]) -> list[str]:
    """Open the tab, let it read the effect, and return what its own box holds."""
    async with host.run_test(size=(120, 40)) as pilot:
        tab = host.query_one(QualityTab)
        tab.shown()
        box = tab.query_one("#quality_effect", Static)
        await _until_shown(pilot, box)
        assert box.display
        console = Console(width=120, record=True, color_system=None)
        console.print(box.content)
        return [line.rstrip() for line in console.export_text().splitlines()]
