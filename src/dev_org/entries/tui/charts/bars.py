"""The bars and the count axis every bar chart of the Stats tab shares (issue #6901).

Plotext draws a bar as wide as its share of the time axis, rounded to whole
columns, so the bars of one chart came out of different widths, some in the
gaps between hours, and a series with nothing in an hour still drew a blank
or a row at the zero line. Here every bar is a vertical line one column wide,
in the column of its slot's middle, and the series of a slot are stacked in
that one bar, each piece from where the one below it ends. A series with
nothing in a slot draws nothing there.

A chart that counts labels its axis with whole numbers from zero up.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from textual_plotext import PlotextPlot

#: A bar is a vertical line of full blocks: a line through one x fills exactly one column,
#: where plotext's own bars round their edges to one or two columns.
MARKER = "sd"
#: A bar's colour: a plotext colour name, or red, green and blue.
Tint = str | tuple[int, int, int]
#: A count axis shows at most about this many steps above zero.
MOST_STEPS = 5
#: How many hours one bar covers in each window: the window's hours and the bar's.
BLOCKS = ((24, 1), (48, 2))
#: A bar covers this many hours in a longer window, such as a week.
LONG_BLOCK = 6


def block_hours(hours: int) -> int:
    """How many hours one bar covers: one in 24 hours, two in 48, six in a week."""
    return next((block for most, block in BLOCKS if hours <= most), LONG_BLOCK)


def in_blocks(ys: Sequence[float], block: int) -> list[float]:
    """Hourly values added up in blocks of ``block`` hours."""
    return [sum(ys[i : i + block]) for i in range(0, len(ys), block)]


def slot_xs(n: int, block: int = 1) -> list[float]:
    """The middle of each of ``n`` slots of ``block`` hours, from the window's start."""
    return [i * block + block / 2 for i in range(n)]


def hourly(parts: Sequence[Sequence[float]]) -> tuple[int, list[float], list[list[float]]]:
    """Hourly series added up in the blocks one bar covers in their window, and each block's middle."""
    block = block_hours(len(parts[0]) if parts else 0)
    blocked = [in_blocks(ys, block) for ys in parts]
    return block, slot_xs(len(blocked[0]) if blocked else 0, block), blocked


def _layer(
    plot: PlotextPlot, xs: Sequence[float], below: list[float], series: tuple[Sequence[float], str, Tint]
) -> None:
    """One series' piece of every bar, on top of ``below``; a slot where it has nothing draws nothing."""
    ys, label, tint = series
    named: str | None = label
    # A series shorter than the slots draws nothing in the slots it does not reach.
    for i, (x, y) in enumerate(zip(xs, ys, strict=False)):
        if y <= 0:
            continue
        plot.plt.plot([x, x], [below[i], below[i] + y], marker=MARKER, color=tint, label=named)
        named = None
        below[i] += y


def stacked(
    plot: PlotextPlot,
    xs: Sequence[float],
    parts: Sequence[Sequence[float]],
    labels: Sequence[str],
    tints: Sequence[Tint],
) -> float:
    """One bar per slot with each part stacked on those before it; returns the tallest total."""
    below = [0.0] * len(xs)
    for ys, label, tint in zip(parts, labels, tints, strict=True):
        _layer(plot, xs, below, ([float(y) for y in ys], label, tint))
    return max([*below, 0.0])


def count_axis(plot: PlotextPlot, top: float) -> None:
    """Whole-number ticks from zero to at least ``top``, and nothing below zero."""
    high = max(1, math.ceil(top))
    step = math.ceil(high / MOST_STEPS)
    whole = range(0, high + step, step)
    plot.plt.ylim(0, whole[-1])
    plot.plt.yticks([float(n) for n in whole], [str(n) for n in whole])
