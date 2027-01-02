"""What the Stats tab shows for each state of its document (issue #2911).

The tab runs in a small app of its own. A stand-in for the plot library writes
down every call, so splitting the function that draws the tab cannot change a
title, an axis or the note beside the chart unnoticed.
"""

from __future__ import annotations

import ast
import asyncio
import inspect
from typing import TYPE_CHECKING, Any

from textual.app import App
from textual.widgets import Static
from textual_plotext import PlotextPlot

from dev_org.entries.tui import stats, stats_box, stats_charts
from dev_org.entries.tui.stats import StatsTab
from dev_org.entries.tui.stats_charts import DRAWERS
from dev_org.entries.tui.tests.complexity_door import complexity

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest
    from textual.app import ComposeResult

#: The highest complexity a function may have.
LIMIT = 10

Call = tuple[str, tuple[Any, ...], dict[str, Any]]
#: The note beside the chart, whether the plot is on screen, and the calls the plot got.
Shown = tuple[str, bool, list[Call]]

MERGES, CHECKS = 0, 6
READING = "Reading the stats..."
BOX = "the figures"
#: Six hours from midnight in Oslo, which is 23:00 UTC the day before.
DOC: dict[str, object] = {
    "start": "2026-12-16T23:00:00+00:00",
    "hours": 6,
    "merges": {"per_hour": [1, 0, 2, 0, 0, 3], "at": []},
    "checks": {"block": 6, "local_min": [8], "ci_min": [5], "ci_failed": [0], "ci_runs": [2]},
}
TIME_AXIS: list[Call] = [("xticks", ([0, 3], ["17.12", "03"]), {}), ("xlim", (0, 6), {})]


class Recorder:
    """Stands in for the plot library and writes down each call in order."""

    def __init__(self) -> None:
        self.calls: list[Call] = []

    def __getattr__(self, name: str) -> Callable[..., None]:
        return lambda *args, **kwargs: self.calls.append((name, args, kwargs))


class OneTab(App[None]):
    """An app that holds the Stats tab and nothing else."""

    def compose(self) -> ComposeResult:
        yield StatsTab()


#: One way to draw the tab: the document read (None while it is still being read), chart, window, curve.
Case = tuple[dict[str, object] | None, int, int, bool]


def _shown_all(monkeypatch: pytest.MonkeyPatch, cases: list[Case]) -> list[Shown]:
    """Draw the tab once for each case in turn, in one app: starting an app costs a tenth of a second."""
    recorder = Recorder()
    monkeypatch.setattr(PlotextPlot, "plt", recorder)
    monkeypatch.setattr(stats_box, "panel", lambda _doc: BOX)

    async def go() -> list[Shown]:
        app = OneTab()
        shown: list[Shown] = []
        async with app.run_test() as pilot:
            await pilot.pause()
            tab = app.query_one(StatsTab)
            for doc, chart, window, curve in cases:
                tab.chart, tab.window, tab.curve = chart, window, curve
                tab.docs.clear()
                if doc is not None:
                    tab.docs[stats.WINDOWS[window]] = doc
                recorder.calls = []
                tab.draw()
                note = str(tab.query_one("#stats_note", Static).content)
                shown.append((note, tab.query_one("#plot", PlotextPlot).display, recorder.calls))
        return shown

    return asyncio.run(go())


def _shown(
    monkeypatch: pytest.MonkeyPatch,
    doc: dict[str, object] | None,
    *,
    chart: int = MERGES,
    window: int = 0,
    curve: bool = False,
) -> Shown:
    """Draw the tab once with ``doc`` as the document read; None while it is still being read."""
    return _shown_all(monkeypatch, [(doc, chart, window, curve)])[0]


def _start(title: str) -> list[Call]:
    """The calls every chart opens with: a clean figure and its title."""
    return [("clear_figure", (), {}), ("title", (f"{title}, Oslo time",), {})]


def _names(calls: list[Call]) -> list[str]:
    return [name for name, _, _ in calls]


#: Every way the test below draws the tab, all in one app.
CASES: dict[str, Case] = {
    "reading": (None, MERGES, 0, False),
    "unread": ({}, MERGES, 0, False),
    "timed out": ({stats.TIMED_OUT: 120}, MERGES, 0, False),
    "merges as bars": (DOC, MERGES, 1, False),
    "merges as a curve": (DOC, MERGES, 0, True),
    "checks as bars": (DOC, CHECKS, 2, False),
    "checks as a curve": (DOC, CHECKS, 2, True),
}


def _check_without_a_chart(shown: dict[str, Shown]) -> None:
    """Still reading leaves the plot alone; a failed read shows an empty plot and says why."""
    assert shown["reading"] == (READING, False, [])
    empty = _start("Merges - last 24 h")
    assert shown["unread"] == ("No stats document could be read.", True, empty)
    timed_out = "The stats command timed out after 120 s, so no stats document could be read."
    assert shown["timed out"] == (timed_out, True, empty)


def _check_merges(shown: dict[str, Shown]) -> None:
    # Merged per hour 1, 0, 2, 0, 0, 3: one bar in the middle of each hour that had any.
    tint = {"marker": "sd", "color": stats_charts.CYAN}
    drawn = [
        *_start("Merges - last 48 h"),
        ("plot", ([0.5, 0.5], [0, 1]), {**tint, "label": "merged in the hour"}),
        ("plot", ([2.5, 2.5], [0, 2]), {**tint, "label": None}),
        ("plot", ([5.5, 5.5], [0, 3]), {**tint, "label": None}),
        ("ylim", (0, 3), {}),
        ("yticks", ([0, 1, 2, 3], ["0", "1", "2", "3"]), {}),
        ("ylabel", ("merged",), {}),
        *TIME_AXIS,
    ]
    assert shown["merges as bars"] == (BOX, True, drawn)
    note, _, calls = shown["merges as a curve"]
    assert note == BOX
    assert _names(calls[2:-2]) == ["plot", "hline", "ylim", "ylabel"]
    assert calls[-2:] == TIME_AXIS


def _check_another_chart(shown: dict[str, Shown]) -> None:
    """The picked chart's own drawer runs, as bars or curves, and the time axis follows it."""
    for case, marker in (("checks as bars", "sd"), ("checks as a curve", "braille")):
        note, on_screen, calls = shown[case]
        assert (note, on_screen) == (BOX, True)
        assert calls[:2] == _start("Time in checks - last 7 days")
        assert (calls[2][0], calls[2][2]["marker"]) == ("plot", marker)
        assert calls[-2:] == TIME_AXIS


def test_the_tab_shows_the_same_in_every_case(monkeypatch: pytest.MonkeyPatch) -> None:
    shown = dict(zip(CASES, _shown_all(monkeypatch, list(CASES.values())), strict=True))
    _check_without_a_chart(shown)
    _check_merges(shown)
    _check_another_chart(shown)


def test_a_chart_nobody_has_built_yet_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(DRAWERS, CHECKS)
    expected = ("This chart comes in a later slice.", True, _start("Time in checks - last 24 h"))
    assert _shown(monkeypatch, DOC, chart=CHECKS) == expected


def test_a_tab_whose_parts_are_gone_draws_nothing() -> None:
    tab = StatsTab()
    tab.docs[stats.WINDOWS[0]] = DOC
    tab.draw()


def test_the_stats_tab_has_no_function_over_ten() -> None:
    tree = ast.parse(inspect.getsource(stats))
    functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    measured = {node.name: complexity(node) for node in functions}
    assert "draw" in measured
    assert {name: n for name, n in measured.items() if n > LIMIT} == {}
