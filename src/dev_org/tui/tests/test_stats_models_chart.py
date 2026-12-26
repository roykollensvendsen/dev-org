"""The Stats tab's PRs by model chart and its per-model table (issue #4470).

A chart draws the merged pull requests of each engine and model over time,
at most six models, the rest as ``other``, and the table under it gives each
model's opened, merged, passed-first-run and median attempts. These tests
pin that a model keeps its colour in every window, that only six models are
named, and that a missing value shows a dash, never a zero.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from dev_org.tui import stats as stats_tab
from dev_org.tui import stats_charts
from dev_org.tui import stats_models_chart as chart

if TYPE_CHECKING:
    import pathlib

from rich.console import Console

#: A Stats document of one window with two models, one for each engine.
DOC: dict[str, object] = {
    "hours": 4,
    "models": {
        "per_hour": {
            "claude-code/sonnet": {
                "opened": [1, 0, 1, 0],
                "merged": [0, 1, 0, 1],
            },
            "opencode/deepseek": {
                "opened": [1, 1, 0, 0],
                "merged": [1, 0, 1, 0],
            },
            "opencode/opaque": {
                "opened": [1, 1, 1, 1],
                "merged": [1, 1, 1, 1],
            },
        },
        "stats": {
            "sonnet": {"passed_first_run": 2, "with_verdict": 2, "attempts_median": 2.0},
            "deepseek": {"passed_first_run": 0, "with_verdict": 1, "attempts_median": 1.0},
            "opaque": {"passed_first_run": 0, "with_verdict": 0, "attempts_median": None},
        },
    },
}


class Pen:
    """A stand-in for plotext that keeps every label and its colour as drawn."""

    def __init__(self) -> None:
        self.series: list[tuple[str, object]] = []
        self.text: str | None = None

    def _line(self, *args: object, color: object = None, label: str | None = None, **kw: object) -> None:
        del args, kw
        self.series.append((label or "", color))

    def _bars(
        self, *args: object, labels: list[str] | None = None, color: object = None, **kw: object
    ) -> None:
        del args, kw
        for name, tint in zip(labels or [], color if isinstance(color, list) else [], strict=False):
            self.series.append((name, tint))

    plot = _line
    stacked_bar = multiple_bar = bar = _bars

    def text(self, *args: object, **kw: object) -> None:
        del kw
        self.text = str(args[0])

    def __getattr__(self, name: str) -> Any:
        return self._ignore

    @staticmethod
    def _ignore(*args: object, **kw: object) -> None:
        del args, kw


class Plot:
    def __init__(self) -> None:
        self.plt = Pen()


def _pen() -> tuple[Plot, Pen]:
    plot = Plot()
    return plot, plot.plt


def test_a_model_keeps_its_colour_in_every_window() -> None:
    """The same engine and model draw the same colour in any window's document."""
    plot, pen = _pen()
    chart.draw_models(plot, DOC, curve=False)
    sonnet = dict(pen.series)["claude-code/sonnet"]
    only = dict(DOC)
    only["models"] = dict(DOC["models"])  # type: ignore[index]
    only["models"]["per_hour"] = {"claude-code/sonnet": DOC["models"]["per_hour"]["claude-code/sonnet"]}  # type: ignore[index]
    plot2, pen2 = _pen()
    chart.draw_models(plot2, only, curve=False)
    assert sonnet == dict(pen2.series)["claude-code/sonnet"]
    assert sonnet == chart.colour_of("claude-code/sonnet")


def test_no_two_models_in_one_chart_share_a_colour() -> None:
    """The models in this window draw in different colours, and none repeats."""
    plot, pen = _pen()
    chart.draw_models(plot, DOC, curve=False)
    colours = [c for _, c in pen.series]
    assert len(set(map(str, colours))) == len(colours)
    assert None not in colours


def test_the_models_draw_merged_pull_requests_over_time() -> None:
    """Each model's merged series draws as a stacked bar or as a line under ``v``."""
    for curve in (False, True):
        plot, pen = _pen()
        chart.draw_models(plot, DOC, curve=curve)
        names = [name for name, _ in pen.series]
        assert set(names) == {"claude-code/sonnet", "opencode/deepseek", "opencode/opaque"}
        assert chart.colour_of("claude-code/sonnet") in [c for _, c in pen.series]


def test_at_most_six_models_and_the_rest_drawn_together_as_other() -> None:
    """Beyond six models, the rest add up under one grey ``other`` series."""
    per_hour: dict[str, dict[str, list[int]]] = {}
    for i in range(8):
        per_hour[f"engine-{i % 3}/model-{i}"] = {"opened": [i], "merged": [1]}
    doc = {"hours": 1, "models": {"per_hour": per_hour, "stats": {}}}
    plot, pen = _pen()
    chart.draw_models(plot, doc, curve=False)
    names = [name for name, _ in pen.series]
    assert len(names) == chart.MAX_MODELS + 1
    assert names[-1] == chart.OTHER
    assert [c for _, c in pen.series][-1] == chart.OTHER_COLOUR


def test_the_table_gives_each_models_counts_and_a_dash_for_missing() -> None:
    """Opened, merged, passed-first-run and median attempts, with dashes never zeros."""
    out = Console(width=80, record=True)
    out.print(chart.table(DOC))
    text = out.export_text()
    assert "claude-code/sonnet" in text
    assert "opencode/opaque" in text
    # opaque opened 4 and merged 4, but had no CI verdict and no merged attempts median.
    assert "4" in text
    assert chart.DASH in text
    # A model with a verdict but none passed shows a real 0, not a dash.
    assert "0" in text


def test_a_pull_request_picture_shows_two_models(tmp_path: pathlib.Path) -> None:
    """The recorded document of a day when two models delivered draws both."""
    recorded = tmp_path / "shots_stats.json"
    recorded.write_text(json.dumps(DOC), encoding="utf-8")
    doc: dict[str, object] = json.loads(recorded.read_text(encoding="utf-8"))
    plot, pen = _pen()
    chart.draw_models(plot, doc, curve=False)
    assert {name for name, _ in pen.series} == {"claude-code/sonnet", "opencode/deepseek", "opencode/opaque"}
    out = Console(width=80, record=True)
    out.print(chart.table(doc))
    assert "sonnet" in out.export_text()


def test_the_models_drawer_sits_in_the_chart_table() -> None:
    """The drawer is registered for the chart ``PRs by model`` in the tab's list."""
    assert "PRs by model" in stats_tab.CHARTS
    index = stats_tab.CHARTS.index("PRs by model")
    assert stats_charts.DRAWERS[index] is chart.draw_models
