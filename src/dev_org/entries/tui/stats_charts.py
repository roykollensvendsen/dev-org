"""The Stats tab's charts 2 to 6, drawn as in ``docs/design/tui-demo/stats_demo.py`` (issue #1450).

Each drawer takes the plot, the stats document and whether ``v`` asked for
curves, and draws one chart from the series the document carries.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.entries.tui import stats_checks_chart, stats_models_chart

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
    states = _part(doc, "states")
    for (name, ys), colour in zip(states.items(), colours(list(states)), strict=True):
        plt.plot(_hour_xs(len(ys)), ys, marker="braille", label=name, color=colour)
    plt.ylabel("PRs")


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
    plt.ylim(0, capacity + 1)
    plt.ylabel(f"of {capacity}")


def draw_outcomes(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """How deliveries end per hour: stacked bars, or one line per outcome under ``v``."""
    plt = plot.plt
    data = _part(doc, "outcomes")
    if not data:
        return
    xs = _hour_xs(len(next(iter(data.values()))))
    tints = colours(list(data))
    if curve:
        for (name, ys), colour in zip(data.items(), tints, strict=True):
            plt.plot(xs, ys, marker="braille", label=name, color=colour)
    else:
        _stacked(plot)(xs, list(data.values()), labels=list(data), width=0.8, color=tints)
    plt.ylabel("deliveries")


def _stage_minutes(stages: dict[str, Any]) -> list[list[float]]:
    """The minutes of each stage per block; a stage of another length than the first counts as zeros."""
    parts = [[float(v) for v in stages.get(key, [])] for key, _, _ in STAGE_PARTS]
    n_blocks = len(parts[0])
    return [p if len(p) == n_blocks else [0.0] * n_blocks for p in parts]


def _stage_lines(plot: PlotextPlot, xs: list[float], parts: list[list[float]]) -> None:
    for ys, (_, label, colour) in zip(parts, STAGE_PARTS, strict=True):
        plot.plt.plot(xs, ys, marker="braille", label=label, color=colour)


def _stage_bars(plot: PlotextPlot, xs: list[float], parts: list[list[float]], block: int) -> None:
    labels = [label for _, label, _ in STAGE_PARTS]
    tints = [colour for _, _, colour in STAGE_PARTS]
    _stacked(plot)(xs, parts, labels=labels, width=block * 0.55, color=tints)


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
        _stage_bars(plot, xs, parts, block)
    top = max([sum(col) for col in zip(*parts, strict=True)] + [1])
    _merged_counts(plot, xs, [int(n) for n in stages.get("merged", [])], top)
    # Head room for the four-line legend in the top left, so the counts sit below it.
    plot.plt.ylim(0, top * 1.8)
    plot.plt.ylabel(f"median minutes per {block} h (number: PRs merged)")


def draw_skips(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """Distinct issues passed over per hour, stacked by the five commonest kinds of reason."""
    plt = plot.plt
    data = _part(doc, "skips")
    if not data:
        plt.text("nothing was skipped", 1, 0)
        return
    ordered = sorted(data.items(), key=lambda kv: -sum(kv[1]))[:5]
    xs = _hour_xs(len(ordered[0][1]))
    names = [k for k, _ in ordered]
    tints = colours(names)
    if curve:
        for (name, ys), colour in zip(ordered, tints, strict=True):
            plt.plot(xs, ys, marker="braille", label=name, color=colour)
    else:
        _stacked(plot)(xs, [v for _, v in ordered], labels=names, width=0.8, color=tints)
    plt.ylabel("issues not picked")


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
    bars: Callable[..., None] = plt.multiple_bar
    bars(
        xs,
        [started, merged, again],
        labels=["started", "merged", "issue started again"],
        width=block * 0.7,
        color=[CYAN, GREEN, ORANGE],
    )
    plt.ylabel(f"per {block} h")


def draw_red(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """Minutes main stood red in each hour."""
    del curve  # always bars, as in the demo
    plt = plot.plt
    ys = [float(m) for m in _part(doc, "red").get("minutes", [])]
    plt.bar(_hour_xs(len(ys)), ys, label="minutes main was red", width=0.8, color=RED)
    plt.ylim(0, 60)
    plt.ylabel("minutes in the hour")


def draw_diagnosed(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """Per block: failures, and how their diagnoses ended (fix PR, issue, no cause)."""
    del curve  # always bars under the failures line, as in the demo
    plt = plot.plt
    part = _part(doc, "diagnosed")
    block, xs = _block_xs(part, "failures")
    if not xs:
        return
    parts = [[int(n) for n in part.get(key, [0] * len(xs))] for key in ("pr", "issue", "none")]
    _stacked(plot)(
        xs,
        parts,
        labels=["fixed in a PR", "cause in an issue", "no cause found"],
        width=block * 0.55,
        color=[GREEN, YELLOW, RED],
    )
    failed = [int(n) for n in part.get("failures", [])]
    plt.plot(xs, failed, marker="braille", label="failures", color=GREY)
    plt.ylabel(f"per {block} h")


#: The drawer of each chart by its place in the list; Merges (0) is drawn by the tab itself.
DRAWERS: dict[int, Callable[..., None]] = {
    1: draw_states,
    2: draw_lanes,
    3: draw_outcomes,
    4: draw_stages,
    5: draw_skips,
    6: stats_checks_chart.draw_checks,
    7: draw_yield,
    8: draw_red,
    9: draw_diagnosed,
    10: stats_models_chart.draw_models,
}
#: The box under a chart that shows its own instead of the figures every other chart shares.
NOTES: dict[int, Callable[[dict[str, object]], RenderableType]] = {
    10: stats_models_chart.table,
}
