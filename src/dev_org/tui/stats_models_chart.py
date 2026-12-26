"""The Stats tab's chart of pull requests per engine and model, and its table (issue #4470).

The stats document's ``models`` part carries, per engine and model, the pull
requests opened and merged hour by hour, and per model how many passed CI on
the first run and the median picks per merged pull request. This chart draws
the merged ones over time, one line or bar per engine and model, the same
colour for a model in every window, at most six models, the rest as ``other``.
Under it a small table gives each model's opened, merged, passed-first-run and
median attempts, with a dash where a value is missing (issue #3305's rule).
"""

from __future__ import annotations

import zlib
from typing import TYPE_CHECKING, Any

from rich.table import Table

if TYPE_CHECKING:
    from collections.abc import Callable

    from textual_plotext import PlotextPlot

#: The most models the chart draws with their own line or bar.
MAX_MODELS = 6
#: The name the models beyond the six are drawn under.
OTHER = "other"
#: What a missing value shows, never a zero (issue #3305).
DASH = "-"
Rgb = tuple[int, int, int]
#: A colour for a model, picked by its name so it stays the same in every window.
PALETTE: tuple[Rgb, ...] = (
    (90, 140, 255),
    (120, 210, 80),
    (235, 200, 60),
    (235, 70, 70),
    (80, 210, 220),
    (250, 150, 40),
    (170, 120, 255),
    (240, 110, 200),
)
#: The colour the rest of the models are drawn under, kept apart from any model.
OTHER_COLOUR: Rgb = (150, 150, 150)


def _part(doc: dict[str, object], key: str) -> dict[str, Any]:
    got = doc.get(key)
    return got if isinstance(got, dict) else {}


def _per_hour(doc: dict[str, object]) -> dict[str, dict[str, list[int]]]:
    got = _part(doc, "models").get("per_hour")
    return got if isinstance(got, dict) else {}


def _stats(doc: dict[str, object]) -> dict[str, dict[str, Any]]:
    got = _part(doc, "models").get("stats")
    return got if isinstance(got, dict) else {}


def _merged_total(row: dict[str, list[int]]) -> int:
    return sum(int(n) for n in row.get("merged", []))


def order(per_hour: dict[str, dict[str, list[int]]]) -> list[str]:
    """The engine/model keys, most merged first, then by name."""
    return sorted(per_hour, key=lambda k: (-_merged_total(per_hour[k]), k))


def colour_of(key: str) -> Rgb:
    """A model's own colour by its name, the same in every window."""
    if key == OTHER:
        return OTHER_COLOUR
    return PALETTE[zlib.crc32(key.encode()) % len(PALETTE)]


def colours(keys: list[str]) -> list[Rgb]:
    """One colour per key, each from the model's name alone, so no window changes it."""
    return [colour_of(key) for key in keys]


def _sum_series(keys: list[str], per_hour: dict[str, dict[str, list[int]]]) -> list[int]:
    """The merged counts of several models added hour by hour."""
    rows = [per_hour[k].get("merged", []) for k in keys]
    return [sum(int(x) for x in col) for col in zip(*rows, strict=True)]


def _series(
    per_hour: dict[str, dict[str, list[int]]],
) -> list[tuple[str, list[int]]]:
    """The chart's series: at most six models by merges, the rest as ``other``."""
    keys = order(per_hour)
    top = keys[:MAX_MODELS]
    rest = keys[MAX_MODELS:]
    series = [(k, [int(n) for n in per_hour[k].get("merged", [])]) for k in top]
    if rest:
        series.append((OTHER, _sum_series(rest, per_hour)))
    return series


def _stacked(plot: PlotextPlot) -> Callable[..., None]:
    """Plotext's stacked bars, which its type hints do not name."""
    draw: Callable[..., None] = plot.plt.stacked_bar
    return draw


def draw_models(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """Merged pull requests over time, one line or bar per engine and model."""
    plt = plot.plt
    per_hour = _per_hour(doc)
    if not per_hour:
        plt.text("no pull requests by model were recorded", 1, 0)
        return
    series = _series(per_hour)
    tints = colours([k for k, _ in series])
    xs = [i + 0.5 for i in range(len(series[0][1]))]
    if curve:
        for (key, ys), colour in zip(series, tints, strict=True):
            plt.plot(xs, ys, marker="braille", label=key, color=colour)
    else:
        _stacked(plot)(
            xs, [ys for _, ys in series], labels=[k for k, _ in series], width=0.8, color=tints
        )
    plt.ylabel("merged")


def _fmt_median(value: float | None) -> str:
    """A median as its number, or a dash when no merged pull request set one."""
    return DASH if value is None else f"{value:g}"


def _passed_first(info: dict[str, Any]) -> str:
    """How many passed CI on the first run, or a dash when no run had a verdict."""
    verdicts = int(info.get("with_verdict", 0))
    return DASH if not verdicts else str(info.get("passed_first_run", 0))


def _other_row(
    grid: Table, per_hour: dict[str, dict[str, list[int]]], rest: list[str]
) -> None:
    """The row for the models beyond the six: their totals, and dashes where a value cannot add."""
    opened = sum(sum(int(n) for n in per_hour[k].get("opened", [])) for k in rest)
    merged = sum(sum(int(n) for n in per_hour[k].get("merged", [])) for k in rest)
    grid.add_row(OTHER, str(opened), str(merged), DASH, DASH)


def _named_row(
    grid: Table, key: str, per_hour: dict[str, dict[str, list[int]]], stats: dict[str, dict[str, Any]]
) -> None:
    """One model's row: its opened, merged, passed-first-run and median attempts."""
    row = per_hour[key]
    opened = sum(int(n) for n in row.get("opened", []))
    merged = sum(int(n) for n in row.get("merged", []))
    model = key.split("/", 1)[1] if "/" in key else key
    info = stats.get(model, {})
    median = info.get("attempts_median")
    grid.add_row(key, str(opened), str(merged), _passed_first(info), _fmt_median(median))


def table(doc: dict[str, object]) -> Table:
    """Each model's opened, merged, passed-first-run and median attempts."""
    per_hour = _per_hour(doc)
    stats = _stats(doc)
    grid = Table(box=None, show_edge=False, pad_edge=False, padding=(0, 1), header_style="dim", expand=False)
    grid.add_column("Model", no_wrap=True)
    grid.add_column("Opened", justify="right")
    grid.add_column("Merged", justify="right")
    grid.add_column("Passed CI first", justify="right")
    grid.add_column("Median attempts", justify="right")
    keys = order(per_hour)
    top = keys[:MAX_MODELS]
    rest = keys[MAX_MODELS:]
    for key in top:
        _named_row(grid, key, per_hour, stats)
    if rest:
        _other_row(grid, per_hour, rest)
    return grid
