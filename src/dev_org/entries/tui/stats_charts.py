"""The Stats tab's charts 2 to 6, drawn as in ``docs/design/tui-demo/stats_demo.py`` (issue #1450).

Each drawer takes the plot, the stats document and whether ``v`` asked for
curves, and draws one chart from the series the document carries.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.entries.tui.charts import bars, checks, models

if TYPE_CHECKING:
    from collections.abc import Callable

    from rich.console import RenderableType
    from textual_plotext import PlotextPlot

ENGINE = "engine writes (picked → PR, less checks)"
WAIT = "PR waits after CI (until merged)"
#: The four parts of a delivery in the Time in each stage chart: key, legend, colour.
STAGE_PARTS = (
    ("engine_min", ENGINE, "cyan"),
    ("local_min", "local checks in the delivery", "magenta"),
    ("ci_min", "CI on GitHub", "blue"),
    ("wait_min", WAIT, "orange"),
)
Rgb = tuple[int, int, int]
BLUE, GREEN, YELLOW, RED = (90, 140, 255), (120, 210, 80), (235, 200, 60), (235, 70, 70)
CYAN, ORANGE, PURPLE = (80, 210, 220), (250, 150, 40), (170, 120, 255)
PINK, GREY = (240, 110, 200), (150, 150, 150)
#: The colour of each line by its name, as in the demo, so a name keeps it in every window.
SERIES_COLOURS: dict[str, Rgb] = {
    # PRs by state
    "open": BLUE,
    "waiting on CI": YELLOW,
    "in conflict": RED,
    "held for you": PINK,
    # How deliveries end
    "PR opened": GREEN,
    "draft or partial": YELLOW,
    "failed": RED,
    # Why not picked
    "lanes full": BLUE,
    "files held by an open PR": ORANGE,
    "waits for another issue": PURPLE,
    "waits for the owner": PINK,
    "waits for you": PINK,
    "too big": RED,
    "too big, must be split": RED,
    "issue not ready": YELLOW,
    "other": GREY,
}
#: Colours handed in this order to a name without its own.
SPARE_COLOURS: tuple[Rgb, ...] = (CYAN, GREEN, ORANGE, PURPLE, PINK, BLUE, YELLOW, RED, GREY)


def colours(names: list[str]) -> list[Rgb]:
    """A colour for each name: its own if it has one, else a spare no other line here uses.

    A name whose own colour an earlier line here already took gets a spare too,
    so two names that share a colour never meet in one chart.
    """
    own = [SERIES_COLOURS.get(n) for n in names]
    spare = [c for c in SPARE_COLOURS if c not in own]
    out: list[Rgb] = []
    for colour in own:
        out.append(colour if colour and colour not in out else spare.pop(0))
    return out


def _part(doc: dict[str, object], key: str) -> dict[str, Any]:
    got = doc.get(key)
    return got if isinstance(got, dict) else {}


def _hour_xs(n: int) -> list[float]:
    return bars.slot_xs(n)


def _lines(plot: PlotextPlot, xs: list[float], series: dict[str, list[float]]) -> float:
    """One line per series, each in its own colour; returns the highest point."""
    for (name, ys), colour in zip(series.items(), colours(list(series)), strict=True):
        plot.plt.plot(xs, ys, marker="braille", label=name, color=colour)
    return max((max(ys, default=0) for ys in series.values()), default=0)


def _counted(plot: PlotextPlot, series: dict[str, list[float]], *, curve: bool) -> int:
    """Hourly counts as stacked bars per block, or one line per hour under ``v``; returns the block."""
    if curve:
        xs = _hour_xs(len(next(iter(series.values()))))
        bars.count_axis(plot, _lines(plot, xs, series))
        return 1
    block, xs, parts = bars.hourly(list(series.values()))
    bars.count_axis(plot, bars.stacked(plot, xs, parts, list(series), colours(list(series))))
    return block


def draw_merged_bars(plot: PlotextPlot, per_hour: list[int]) -> None:
    """The Merges chart's bars: pull requests merged in each hour, or block of hours."""
    block = _counted(plot, {"merged in the hour": [float(n) for n in per_hour]}, curve=False)
    plot.plt.ylabel("merged" if block == 1 else f"merged per {block} h")


def draw_states(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """PRs open, waiting on CI, in conflict and held for the owner, one line each per hour."""
    del curve  # always lines, as in the demo
    states = _part(doc, "states")
    xs = _hour_xs(len(next(iter(states.values()), [])))
    bars.count_axis(plot, _lines(plot, xs, states))
    plot.plt.ylabel("PRs")


def draw_lanes(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """Lanes working every five minutes, under a red line at the configured number of lanes."""
    del curve  # always a line, as in the demo
    plt = plot.plt
    lanes = _part(doc, "lanes")
    in_use = [int(n) for n in lanes.get("in_use", [])]
    steps = int(lanes.get("per_hour_steps", 12)) or 12
    capacity = int(lanes.get("capacity", 1)) or 1
    xs = [s / steps for s in range(len(in_use))]
    plt.plot(xs, in_use, marker="braille", label="lanes working", color=BLUE)
    plt.hline(capacity, "red")
    bars.count_axis(plot, capacity + 1)
    plt.ylabel(f"of {capacity}")


def draw_outcomes(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """How deliveries end per hour: stacked bars, or one line per outcome under ``v``."""
    data = _part(doc, "outcomes")
    if not data:
        return
    block = _counted(plot, data, curve=curve)
    plot.plt.ylabel(f"deliveries per {block} h")


def _stage_minutes(stages: dict[str, Any]) -> list[list[float]]:
    """The minutes of each stage per block; a stage of another length than the first counts as zeros."""
    parts = [[float(v) for v in stages.get(key, [])] for key, _, _ in STAGE_PARTS]
    n_blocks = len(parts[0])
    return [p if len(p) == n_blocks else [0.0] * n_blocks for p in parts]


def _stage_lines(plot: PlotextPlot, xs: list[float], parts: list[list[float]]) -> None:
    for ys, (_, label, colour) in zip(parts, STAGE_PARTS, strict=True):
        plot.plt.plot(xs, ys, marker="braille", label=label, color=colour)


def _stage_bars(plot: PlotextPlot, xs: list[float], parts: list[list[float]]) -> None:
    labels = [label for _, label, _ in STAGE_PARTS]
    tints = [colour for _, _, colour in STAGE_PARTS]
    bars.stacked(plot, xs, parts, labels, tints)


def _merged_counts(plot: PlotextPlot, xs: list[float], counts: list[int], top: float) -> None:
    """The number of PRs merged above each block that had any."""
    for x, n in zip(xs, counts, strict=False):
        if n:
            plot.plt.text(f"{n}", x, top * 1.05, alignment="center", color="gray")


def draw_stages(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """Median minutes per block the engine worked and the PR waited, with the number merged above."""
    stages = _part(doc, "stages")
    block, xs = _block_xs(stages, STAGE_PARTS[0][0])
    if not xs:
        return
    parts = _stage_minutes(stages)
    if curve:
        _stage_lines(plot, xs, parts)
    else:
        _stage_bars(plot, xs, parts)
    top = max([sum(col) for col in zip(*parts, strict=True)] + [1])
    _merged_counts(plot, xs, [int(n) for n in stages.get("merged", [])], top)
    # Head room for the four-line legend in the top left, so the counts sit below it.
    plot.plt.ylim(0, top * 1.8)
    plot.plt.ylabel(f"median minutes per {block} h (number: PRs merged)")


def draw_skips(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """Distinct issues passed over per hour, stacked by the five commonest kinds of reason."""
    data = _part(doc, "skips")
    if not data:
        plot.plt.text("nothing was skipped", 1, 0)
        return
    ordered = dict(sorted(data.items(), key=lambda kv: -sum(kv[1]))[:5])
    block = _counted(plot, ordered, curve=curve)
    plot.plt.ylabel(f"issues not picked per {block} h")


def _block_xs(part: dict[str, Any], key: str) -> tuple[int, list[float]]:
    block = int(part.get("block", 2)) or 2
    return block, [i * block + block / 2 for i in range(len(part.get(key, [])))]


def draw_yield(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """Per block: deliveries started, PRs merged, issues started again; ``v`` shows merged per start."""
    plt = plot.plt
    part = _part(doc, "yield")
    block, xs = _block_xs(part, "started")
    started = [int(n) for n in part.get("started", [])]
    merged = [int(n) for n in part.get("merged", [])]
    again = [int(n) for n in part.get("again", [])]
    if not xs:
        return
    if curve:
        ratio = [m / s if s else 0 for s, m in zip(started, merged, strict=True)]
        plt.plot(xs, ratio, marker="braille", label="merged per start", color=GREEN)
        plt.hline(1, "gray")
        plt.ylim(0, max([*ratio, 1.2]))
        plt.ylabel(f"merged per start, per {block} h (line: 1)")
        return
    labels = ["started", "merged", "issue started again"]
    top = bars.stacked(plot, xs, [started, merged, again], labels, [CYAN, GREEN, ORANGE])
    bars.count_axis(plot, top)
    plt.ylabel(f"per {block} h")


def draw_red(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """Minutes main stood red in each hour, or in each block of hours in a longer window."""
    del curve  # always bars, as in the demo
    block, xs, parts = bars.hourly([[float(m) for m in _part(doc, "red").get("minutes", [])]])
    bars.stacked(plot, xs, parts, ["minutes main was red"], [RED])
    plot.plt.ylim(0, 60 * block)
    plot.plt.ylabel("minutes in the hour" if block == 1 else f"minutes in {block} h")


def draw_diagnosed(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """Per block: failures, and how their diagnoses ended (fix PR, issue, no cause)."""
    del curve  # always bars under the failures line, as in the demo
    plt = plot.plt
    part = _part(doc, "diagnosed")
    block, xs = _block_xs(part, "failures")
    if not xs:
        return
    parts = [[int(n) for n in part.get(key, [0] * len(xs))] for key in ("pr", "issue", "none")]
    labels = ["fixed in a PR", "cause in an issue", "no cause found"]
    top = bars.stacked(plot, xs, parts, labels, [GREEN, YELLOW, RED])
    failed = [int(n) for n in part.get("failures", [])]
    plt.plot(xs, failed, marker="braille", label="failures", color=GREY)
    bars.count_axis(plot, max([top, *failed]))
    plt.ylabel(f"per {block} h")


#: The drawer of each chart by its place in the list; Merges (0) is drawn by the tab itself.
DRAWERS: dict[int, Callable[..., None]] = {
    1: draw_states,
    2: draw_lanes,
    3: draw_outcomes,
    4: draw_stages,
    5: draw_skips,
    6: checks.draw_checks,
    7: draw_yield,
    8: draw_red,
    9: draw_diagnosed,
    10: models.draw_models,
}
#: The box under a chart that shows its own instead of the figures every other chart shares.
NOTES: dict[int, Callable[[dict[str, object]], RenderableType]] = {
    10: models.table,
}
