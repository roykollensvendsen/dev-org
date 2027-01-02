"""The Stats tab's chart "PRs by model" and the table under it (issue #4470).

The stats document's ``models`` part (issue #4469) counts, for each engine
and model, the pull requests opened and merged in every hour of the window,
and per model how often the first CI run passed and the median number of
attempts. The chart stacks the merged pull requests of the six models that
merged most, the rest together as "other". A model keeps its colour in every
window, because the colour follows from its name alone. The table under the
chart gives each model's numbers, and a dash where the trace has none.
"""

from __future__ import annotations

import math
import zlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from rich.table import Table

if TYPE_CHECKING:
    from collections.abc import Callable

    from textual_plotext import PlotextPlot

#: At most this many models get a colour of their own; the rest are drawn as one.
TOP = 6
OTHER = "other"
#: What a figure shows when the trace has nothing to measure it by.
NONE = "-"
Rgb = tuple[int, int, int]
GREY: Rgb = (150, 150, 150)
#: The colours a model's name picks from; grey is kept for "other".
PALETTE: tuple[Rgb, ...] = (
    (80, 210, 220),
    (120, 210, 80),
    (250, 150, 40),
    (170, 120, 255),
    (240, 110, 200),
    (90, 140, 255),
    (235, 200, 60),
    (235, 70, 70),
)


@dataclass(frozen=True)
class Row:
    """One line of the table: a model and its four figures, as shown."""

    name: str
    opened: str
    merged: str
    first_ci: str
    attempts: str


def _part(doc: dict[str, object]) -> dict[str, Any]:
    got = doc.get("models")
    return got if isinstance(got, dict) else {}


def _series(doc: dict[str, object]) -> dict[str, dict[str, list[int]]]:
    """Per engine/model its opened and merged pull requests per hour."""
    got = _part(doc).get("per_hour")
    return got if isinstance(got, dict) else {}


def _count(counts: dict[str, list[int]], key: str) -> list[int]:
    return [int(n) for n in counts.get(key, [])]


def ranked(doc: dict[str, object]) -> list[str]:
    """The engine/model names, those that merged most first, then those that opened most."""
    series = _series(doc)

    def order(name: str) -> tuple[int, int, str]:
        return (-sum(_count(series[name], "merged")), -sum(_count(series[name], "opened")), name)

    return sorted(series, key=order)


def _summed(lists: list[list[int]]) -> list[int]:
    return [sum(col) for col in zip(*lists, strict=True)]


def grouped(doc: dict[str, object], key: str = "merged") -> dict[str, list[int]]:
    """The top six names' counts per hour, and the rest added up under "other"."""
    series = _series(doc)
    names = ranked(doc)
    out = {name: _count(series[name], key) for name in names[:TOP]}
    rest = [_count(series[name], key) for name in names[TOP:]]
    if rest:
        out[OTHER] = _summed(rest)
    return out


def colour(name: str) -> Rgb:
    """The colour a name always gets alone: grey for "other", else one the name picks."""
    if name == OTHER:
        return GREY
    return PALETTE[zlib.crc32(name.encode()) % len(PALETTE)]


def colours(names: list[str]) -> list[Rgb]:
    """A colour per name: its own, or the next free one when an earlier name here took it."""
    out: list[Rgb] = []
    for name in names:
        tint = colour(name)
        step = PALETTE.index(tint) if tint in PALETTE else 0
        while tint in out and tint != GREY:
            step += 1
            tint = PALETTE[step % len(PALETTE)]
        out.append(tint)
    return out


#: How many hours one bar covers in each window: the window's hours and the bar's.
BLOCKS = ((24, 1), (48, 2))
#: A bar covers this many hours in a longer window, such as a week.
LONG_BLOCK = 6


def block_hours(hours: int) -> int:
    """How many hours one bar covers: one in 24 hours, two in 48, six in a week."""
    return next((block for most, block in BLOCKS if hours <= most), LONG_BLOCK)


def _blocks(ys: list[int], block: int) -> list[int]:
    return [sum(ys[i : i + block]) for i in range(0, len(ys), block)]


def draw_models(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """Merged pull requests per block, stacked by model, or one line per model under ``v``."""
    plt = plot.plt
    series = grouped(doc)
    if not series:
        plt.text("no pull request was opened or merged", 1, 0)
        return
    hours = len(next(iter(series.values())))
    block = block_hours(hours)
    names = list(series)
    parts = [_blocks(series[name], block) for name in names]
    xs = [i * block + block / 2 for i in range(math.ceil(hours / block))]
    tints = colours(names)
    if curve:
        for name, ys, tint in zip(names, parts, tints, strict=True):
            plt.plot(xs, ys, marker="braille", label=name, color=tint)
    else:
        # Plotext's stacked bars take lists of labels and colours its type hints do not name.
        bars: Callable[..., None] = plt.stacked_bar
        bars(xs, parts, labels=names, width=block * 0.8, color=tints)
    plt.ylabel(f"PRs merged per {block} h")


def _stat(doc: dict[str, object], name: str) -> dict[str, Any]:
    """The first-run and attempts figures of a name's model; empty for "other"."""
    stats = _part(doc).get("stats")
    got = stats.get(name.partition("/")[2]) if isinstance(stats, dict) else None
    return got if isinstance(got, dict) else {}


def _first_ci(stat: dict[str, Any]) -> str:
    seen = int(stat.get("with_verdict") or 0)
    return f"{int(stat.get('passed_first_run') or 0)}/{seen}" if seen else NONE


def _attempts(stat: dict[str, Any]) -> str:
    median = stat.get("attempts_median")
    return NONE if median is None else f"{float(median):g}"


def rows(doc: dict[str, object]) -> list[Row]:
    """The table's lines, in the chart's order, "other" last."""
    opened, merged = grouped(doc, "opened"), grouped(doc)
    out = []
    for name in merged:
        stat = _stat(doc, name)
        counts = f"{sum(opened[name])}", f"{sum(merged[name])}"
        out.append(Row(name, *counts, _first_ci(stat), _attempts(stat)))
    return out


def table(doc: dict[str, object]) -> Table:
    """The table under the chart: each model in its chart colour, and its four figures."""
    grid = Table(box=None, show_edge=False, pad_edge=False, padding=(0, 2), header_style="dim")
    for label in ("Model", "Opened", "Merged", "CI passed first time", "Median attempts"):
        grid.add_column(label, no_wrap=True, justify="left" if label == "Model" else "right")
    found = rows(doc)
    for row, (r, g, b) in zip(found, colours([row.name for row in found]), strict=True):
        grid.add_row(f"[rgb({r},{g},{b})]■[/] {row.name}", row.opened, row.merged, row.first_ci, row.attempts)
    if not found:
        grid.add_row("[dim]no model opened or merged a pull request[/dim]", NONE, NONE, NONE, NONE)
    return grid
