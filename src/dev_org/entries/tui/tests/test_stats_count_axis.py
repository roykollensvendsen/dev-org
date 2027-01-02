"""Every Stats bar chart has even bars and whole counts (issue #6901).

Each chart is drawn here by the tab's own drawing step on a real plotext
figure, and the text it builds is read as the screen shows it: the labels left
of the count axis, the colours of the cells, and the columns the bars stand in.
A stand-in for the plot could not see a bar one column too wide, which is why
the charts got untidy unnoticed.
"""

from __future__ import annotations

import itertools
import json
import re
from types import SimpleNamespace
from typing import Any, cast

from textual_plotext.plot import Plot

from dev_org.entries.tui import shots_tabs, stats
from dev_org.entries.tui.charts import bars, models

#: Roughly the chart's size in the pull request pictures: 120 columns less the chart list.
SIZE = (94, 26)
#: The charts that draw bars, by name; each counts something, or minutes.
BAR_CHARTS = (
    "Merges",
    "How deliveries end",
    "Time in each stage",
    "Why not picked",
    "Time in checks",
    "Merged per start",
    "Main red",
    "Failures diagnosed",
    "PRs by model",
)
_COLOUR = re.compile(r"\x1b\[[0-9;]*m")
#: A cell: the colour codes before it, and its one character.
_CELL = re.compile(r"((?:\x1b\[[0-9;]*m)*)([^\x1b])")
BLOCK = "█"


def fixed_day() -> dict[str, object]:
    """The fixed stats day behind the pull request pictures."""
    doc: dict[str, object] = json.loads(shots_tabs.STATS_DOC.read_text(encoding="utf-8"))
    return doc


def drawn(chart: str, doc: dict[str, object], *, curve: bool = False) -> list[str]:
    """The rows of the chart as the tab draws it, colour codes kept."""
    plot = Plot()
    plot.plotsize(*SIZE)
    tab = SimpleNamespace(chart=stats.CHARTS.index(chart), curve=curve)
    stats.StatsTab.draw_chart(cast("Any", tab), cast("Any", SimpleNamespace(plt=plot)), doc)
    return str(plot.build()).splitlines()


def plain(rows: list[str]) -> list[str]:
    return [_COLOUR.sub("", row) for row in rows]


def tick_labels(rows: list[str]) -> list[str]:
    """The labels left of the count axis, top down."""
    return [row.split("┤")[0].strip() for row in plain(rows) if "┤" in row]


def zero_row(rows: list[str]) -> int:
    """The row of the zero line: the lowest row with a tick label."""
    return max(i for i, row in enumerate(plain(rows)) if "┤" in row)


def bar_columns(rows: list[str]) -> list[int]:
    """The columns of the zero row a bar stands in: every bar has a cell there."""
    row = plain(rows)[zero_row(rows)]
    return [i for i, ch in enumerate(row) if ch == BLOCK]


def tint_code(rgb: tuple[int, int, int]) -> str:
    return "38;2;{};{};{}m".format(*rgb)


def _whole_from_zero(labels: list[str]) -> bool:
    return bool(labels) and all(label.isdigit() for label in labels) and labels[-1] == "0"


def test_a_count_axis_has_only_whole_numbers_from_zero() -> None:
    empty = {**fixed_day(), "states": {name: [0] * 24 for name in ("open", "waiting on CI")}}
    for chart, doc in (("PRs by state", empty), ("PRs by model", fixed_day())):
        for curve in (False, True):
            labels = tick_labels(drawn(chart, doc, curve=curve))
            # A fraction such as 0.33 or a negative one such as -0.33 has a character no digit is.
            assert _whole_from_zero(labels), (chart, curve, labels)
    for chart in ("Merges", "How deliveries end", "Why not picked", "Merged per start", "Failures diagnosed"):
        assert _whole_from_zero(tick_labels(drawn(chart, fixed_day()))), chart


def test_a_model_that_merged_nothing_draws_no_cell_below_the_zero_line() -> None:
    doc = fixed_day()
    rows = drawn("PRs by model", doc)
    names = list(models.grouped(doc))
    codes = [tint_code(rgb) for rgb in models.colours(names)]
    # On the fixed day each model merged nothing in most hours, so a zero drawn as a bar would show.
    below = rows[zero_row(rows) + 1 :]
    assert not [code for code in codes for row in below if code in row]
    # And none of a model's colour sits in a column without a bar of its own.
    zero = _CELL.findall(rows[zero_row(rows)])
    blanks = [colours for colours, ch in zero if ch != BLOCK and any(code in colours for code in codes)]
    assert not blanks


#: Where each bar chart's series are in the stats document: its part, and the series drawn as bars.
SOURCES: dict[str, tuple[str, tuple[str, ...]]] = {
    "Merges": ("merges", ("per_hour",)),
    "How deliveries end": ("outcomes", ("PR opened", "draft or partial", "failed")),
    "Time in each stage": ("stages", ("engine_min",)),
    "Why not picked": ("skips", ("lanes full", "waits for another issue", "issue not ready")),
    "Time in checks": ("checks", ("local_min", "ci_min")),
    "Merged per start": ("yield", ("started", "merged")),
    "Main red": ("red", ("minutes",)),
    "Failures diagnosed": ("diagnosed", ("pr", "issue", "none")),
}


def _slot_count(chart: str, doc: dict[str, object]) -> int:
    """How many slots of the chart had anything to draw, from the document itself."""
    series: list[list[float]]
    if chart == "PRs by model":
        series = [[float(n) for n in ys] for ys in models.grouped(doc).values()]
    else:
        part, keys = SOURCES[chart]
        series = [cast("dict[str, list[float]]", doc[part])[key] for key in keys]
    return sum(1 for col in zip(*series, strict=True) if sum(col) > 0)


def test_every_bar_chart_draws_one_even_bar_in_its_own_column_per_slot() -> None:
    doc = fixed_day()
    for chart in BAR_CHARTS:
        columns = bar_columns(drawn(chart, doc))
        # Some counts on the fixed day, so the chart has bars to look at.
        assert columns, chart
        # Every bar one column wide: no two neighbouring columns both hold a bar.
        assert all(b - a > 1 for a, b in itertools.pairwise(columns)), (chart, columns)
        # One bar for each slot that had anything, none sharing a column with another.
        assert len(columns) == _slot_count(chart, doc), (chart, columns)


def test_the_bars_stand_in_the_middle_of_their_slots() -> None:
    assert bars.slot_xs(3) == [0.5, 1.5, 2.5]
    assert bars.slot_xs(2, 6) == [3, 9]
    assert bars.hourly([[1, 2, 3, 4]]) == (1, [0.5, 1.5, 2.5, 3.5], [[1, 2, 3, 4]])
    assert bars.hourly([[1] * 48]) == (2, bars.slot_xs(24, 2), [[2] * 24])
