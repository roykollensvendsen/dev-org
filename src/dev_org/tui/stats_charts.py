"""The Stats tab's charts 2 to 6, drawn as in ``docs/design/tui-demo/stats_demo.py`` (issue #1450).

Each drawer takes the plot, the stats document and whether ``v`` asked for
curves, and draws one chart from the series the document carries.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.tui import stats_checks_chart

if TYPE_CHECKING:
    from collections.abc import Callable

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
OUTCOME_COLOURS = ["green", "yellow", "red"]


def _part(doc: dict[str, object], key: str) -> dict[str, Any]:
    got = doc.get(key)
    return got if isinstance(got, dict) else {}


def _stacked(plot: PlotextPlot) -> Callable[..., None]:
    """Plotext's stacked bars, which take a list of labels and colours its type hints do not name."""
    draw: Callable[..., None] = plot.plt.stacked_bar
    return draw


def _hour_xs(n: int) -> list[float]:
    return [i + 0.5 for i in range(n)]


def draw_states(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """PRs open, waiting on CI, in conflict and held for the owner, one line each per hour."""
    del curve  # always lines, as in the demo
    plt = plot.plt
    for name, ys in _part(doc, "states").items():
        plt.plot(_hour_xs(len(ys)), ys, marker="braille", label=name)
    plt.ylabel("PRs")


def draw_lanes(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """Lanes working every five minutes, under a red line at the configured number of lanes."""
    del curve  # always a line, as in the demo
    plt = plot.plt
    lanes = _part(doc, "lanes")
    in_use = [int(n) for n in lanes.get("in_use", [])]
    steps = int(lanes.get("per_hour_steps", 12)) or 12
    capacity = int(lanes.get("capacity", 1)) or 1
    plt.plot([s / steps for s in range(len(in_use))], in_use, marker="braille", label="lanes working")
    plt.hline(capacity, "red")
    plt.ylim(0, capacity + 1)
    plt.ylabel(f"of {capacity}")


def draw_outcomes(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """How deliveries end per hour: stacked bars, or one line per outcome under ``v``."""
    plt = plot.plt
    data = _part(doc, "outcomes")
    if not data:
        return
    xs = _hour_xs(len(next(iter(data.values()))))
    if curve:
        for name, ys in data.items():
            plt.plot(xs, ys, marker="braille", label=name)
    else:
        _stacked(plot)(xs, list(data.values()), labels=list(data), width=0.8, color=OUTCOME_COLOURS)
    plt.ylabel("deliveries")


def draw_stages(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """Median minutes per block the engine worked and the PR waited, with the number merged above."""
    plt = plot.plt
    stages = _part(doc, "stages")
    block = int(stages.get("block", 2)) or 2
    parts = [[float(v) for v in stages.get(key, [])] for key, _, _ in STAGE_PARTS]
    counts = [int(n) for n in stages.get("merged", [])]
    if not parts[0]:
        return
    n_blocks = len(parts[0])
    parts = [p if len(p) == n_blocks else [0.0] * n_blocks for p in parts]
    xs = [i * block + block / 2 for i in range(n_blocks)]
    labels = [label for _, label, _ in STAGE_PARTS]
    colours = [colour for _, _, colour in STAGE_PARTS]
    if curve:
        for ys, label, colour in zip(parts, labels, colours, strict=True):
            plt.plot(xs, ys, marker="braille", label=label, color=colour)
    else:
        _stacked(plot)(xs, parts, labels=labels, width=block * 0.55, color=colours)
    top = max([sum(col) for col in zip(*parts, strict=True)] + [1])
    for x, n in zip(xs, counts, strict=False):
        if n:
            plt.text(f"{n}", x, top * 1.05, alignment="center", color="gray")
    # Head room for the four-line legend in the top left, so the counts sit below it.
    plt.ylim(0, top * 1.8)
    plt.ylabel(f"median minutes per {block} h (number: PRs merged)")


def draw_skips(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """Distinct issues passed over per hour, stacked by the five commonest kinds of reason."""
    plt = plot.plt
    data = _part(doc, "skips")
    if not data:
        plt.text("nothing was skipped", 1, 0)
        return
    ordered = sorted(data.items(), key=lambda kv: -sum(kv[1]))[:5]
    xs = _hour_xs(len(ordered[0][1]))
    if curve:
        for name, ys in ordered:
            plt.plot(xs, ys, marker="braille", label=name)
    else:
        _stacked(plot)(xs, [v for _, v in ordered], labels=[k for k, _ in ordered], width=0.8)
    plt.ylabel("issues not picked")


#: The drawer of each chart by its place in the list; Merges (0) is drawn by the tab itself.
DRAWERS: dict[int, Callable[..., None]] = {
    1: draw_states,
    2: draw_lanes,
    3: draw_outcomes,
    4: draw_stages,
    5: draw_skips,
    6: stats_checks_chart.draw_checks,
}
