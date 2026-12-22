"""The Stats tab's chart 7, Time in checks (issue #1456, TUI-9).

The median minutes of the local checks and of CI per time block, side by side
as bars or as two lines under ``v``, with the number of CI runs that failed
marked in red above each block.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

    from textual_plotext import PlotextPlot

LOCAL = "local checks in a delivery (median)"
CI = "CI on GitHub (median)"


def _minutes(data: dict[str, Any], key: str) -> list[float]:
    return [float(v) for v in data.get(key, [])]


def _counts(data: dict[str, Any], key: str) -> list[int]:
    return [int(n) for n in data.get(key, [])]


def _lines(plot: PlotextPlot, xs: list[float], local: list[float], ci: list[float]) -> None:
    plot.plt.plot(xs, local, marker="braille", label=LOCAL, color="magenta")
    plot.plt.plot(xs, ci, marker="braille", label=CI, color="blue")


def _failed_marks(plot: PlotextPlot, xs: list[float], data: dict[str, Any], height: float) -> None:
    """Failed and all CI runs above each block that had any, in red when one failed."""
    for x, bad, n in zip(xs, _counts(data, "ci_failed"), _counts(data, "ci_runs"), strict=False):
        if n:
            plot.plt.text(f"{bad}/{n}", x, height, alignment="center", color="red" if bad else "gray")


def draw_checks(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """Median minutes of the local checks and of CI per block, with failed CI runs marked."""
    plt = plot.plt
    got = doc.get("checks")
    data: dict[str, Any] = got if isinstance(got, dict) else {}
    block = int(data.get("block", 2)) or 2
    local, ci = _minutes(data, "local_min"), _minutes(data, "ci_min")
    if not local:
        plt.text("no checks were measured", 1, 0)
        return
    xs = [i * block + block / 2 for i in range(len(local))]
    if curve:
        _lines(plot, xs, local, ci)
    else:
        # Plotext's side-by-side bars take lists of labels and colours its type hints do not name.
        bars: Callable[..., None] = plt.multiple_bar
        bars(xs, [local, ci], labels=[LOCAL, CI], width=block * 0.6, color=["magenta", "blue"])
    top = max([*local, *ci, 1.0])
    _failed_marks(plot, xs, data, top * 1.08)
    plt.ylim(0, top * 1.2)
    plt.ylabel(f"median minutes per {block} h (red: CI runs failed/all)")
