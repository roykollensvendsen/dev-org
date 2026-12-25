"""The Quality tab shows what decoupling did for deliveries (issue #4190).

The whole system's delivery effect, read from the trace, weighs more than the
structural grades: how many modules a merged delivery touched, the share of
pull requests whose first CI run was red, and the attempts a merged issue
took, for this week and the week before. The Summary view draws these under
its bottleneck line; a week without deliveries reads as a dash, never as 0.
"""

from __future__ import annotations

import asyncio
import threading
from typing import TYPE_CHECKING, Any

from textual.app import App, ComposeResult
from textual.widgets import Static

from dev_org.tui.quality import rows as quality_rows
from dev_org.tui.quality import screen as quality_tab
from dev_org.tui.quality.screen import QualityTab

if TYPE_CHECKING:
    import pytest


def _effect(value: float | None, deliveries: int) -> dict[str, Any]:
    """One delivery-effect measure: its median, and how many deliveries back it."""
    return {"value": value, "deliveries": deliveries}


def _doc(
    this: dict[str, Any] | None = None,
    last: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A quality document with a whole system and a delivery effect for both weeks."""
    if this is None:
        this = {
            "modules_per_merged_delivery": _effect(2.0, 3),
            "first_ci_red_share": _effect(0.333, 3),
            "attempts_per_merged_issue": _effect(2.0, 3),
        }
    if last is None:
        last = {name: _effect(None, 0) for name in this}
    return {
        "system": {"grade": "B", "grades": {"coupling": "E"}},
        "layers": [],
        "modules": [],
        "delivery_effect": {"last_7_days": this, "7_days_before": last},
    }


def test_one_line_per_week_shows_the_three_measures_and_their_deliveries() -> None:
    lines = quality_rows.delivery_effect(_doc())
    assert len(lines) == 2
    this, last = (line.plain for line in lines)
    assert "this week: 2.0 modules/delivery (3)" in this
    assert "33% first CI red (3)" in this
    assert "2.0 attempts/issue (3)" in this
    assert "last week:" in last


def test_a_week_without_deliveries_shows_a_dash_never_zero() -> None:
    last = quality_rows.delivery_effect(_doc())[1].plain
    for measure in ("modules/delivery (0)", "first CI red (0)", "attempts/issue (0)"):
        assert f"\u2013 {measure}" in last
    assert "0.0" not in last


def test_no_delivery_effect_kept_draws_nothing() -> None:
    assert quality_rows.delivery_effect({"system": {"grade": "B"}}) == []


def test_a_measure_without_deliveries_stands_alone_as_a_dash() -> None:
    doc = _doc(
        {
            "modules_per_merged_delivery": _effect(1.5, 2),
            "first_ci_red_share": _effect(None, 0),
            "attempts_per_merged_issue": _effect(None, 0),
        }
    )
    this = quality_rows.delivery_effect(doc)[0].plain
    assert "1.5 modules/delivery (2)" in this
    assert "\u2013 first CI red (0)" in this


def _shown(tab: QualityTab) -> str:
    return str(tab.query_one("#quality_why", Static).render())


def _host(doc: dict[str, Any]) -> App[None]:
    """A minimal app holding the Quality tab fed by ``doc``; it reads nothing yet."""

    async def reader() -> dict[str, Any]:
        return doc

    class Host(App[None]):
        def compose(self) -> ComposeResult:
            yield QualityTab(reader=reader)

    return Host()


def test_the_summary_draws_the_weeks_under_the_bottleneck_line() -> None:
    doc = _doc()

    async def go() -> str:
        host = _host(doc)
        async with host.run_test(size=(140, 40)) as pilot:
            tab = host.screen.query_one(QualityTab)
            tab.doc = doc
            tab.draw()
            await pilot.pause()
            return _shown(tab)

    why = asyncio.run(go())
    assert "bottleneck" in why
    assert "this week: 2.0 modules/delivery (3)" in why
    assert "last week:" in why


def test_another_view_leaves_the_delivery_effect_out() -> None:
    doc = _doc()

    async def go() -> str:
        host = _host(doc)
        async with host.run_test(size=(140, 40)) as pilot:
            tab = host.screen.query_one(QualityTab)
            tab.doc = doc
            tab.action_view(1)  # Hotspots, whose bottom line names the bottleneck alone
            tab.draw()
            await pilot.pause()
            return _shown(tab)

    assert "this week:" not in asyncio.run(go())


def _open_on_the_trace(monkeypatch: pytest.MonkeyPatch, doc: dict[str, Any], effect: Any) -> App[None]:
    """A host whose Quality tab reads dev-org's own document, with every slow read faked."""
    kept = dict(doc)

    async def read() -> dict[str, Any]:
        return kept

    monkeypatch.setattr(quality_tab, "read_quality", read)
    monkeypatch.setattr(quality_tab, "read_history", list)
    monkeypatch.setattr("dev_org.core.quality.deliveries.recent", dict)
    monkeypatch.setattr("dev_org.core.quality.delivery_effect.recent", effect)
    monkeypatch.setattr("dev_org.follow.module_work.read", dict)

    class Host(App[None]):
        def compose(self) -> ComposeResult:
            yield QualityTab()  # its own reader, so it reads the trace as on the real tab

    return Host()


async def _until(pilot: Any, tab: QualityTab, words: str) -> str:
    """What the line under the view says once it holds ``words``, or after two seconds."""
    for _ in range(40):
        await pilot.pause(0.05)
        if words in _shown(tab):
            break
    return _shown(tab)


def test_the_grades_do_not_wait_for_the_delivery_effect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Opening the tab reads the effect from the trace after the grades are drawn, not before."""
    doc = _doc()
    effect: dict[str, Any] = doc.pop("delivery_effect")
    let_go = threading.Event()

    def slow_effect() -> dict[str, Any]:
        let_go.wait(5)
        return effect

    async def go() -> tuple[str, str]:
        host = _open_on_the_trace(monkeypatch, doc, slow_effect)
        async with host.run_test(size=(140, 40)) as pilot:
            tab = host.screen.query_one(QualityTab)
            tab.shown()
            before = await _until(pilot, tab, "bottleneck")
            let_go.set()
            return before, await _until(pilot, tab, "this week:")

    before, after = asyncio.run(go())
    assert "bottleneck" in before
    assert "this week:" not in before
    assert "this week: 2.0 modules/delivery (3)" in after
    assert "last week: \u2013 modules/delivery (0)" in after
