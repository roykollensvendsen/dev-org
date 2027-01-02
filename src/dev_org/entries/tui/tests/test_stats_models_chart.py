"""The Stats tab's chart "PRs by model" and the table under it (issue #4470).

The chart is drawn from the ``models`` part the stats command writes (issue
#4469), so these tests build that document from a few trace records, the way
``dev-org stats --json`` does, and let the tab draw it in all three windows.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from rich.table import Table

from dev_org.entries.commands import stats as stats_cmd
from dev_org.entries.commands.stats import stats_series
from dev_org.entries.tui import stats, stats_charts
from dev_org.entries.tui.charts import bars, models

if TYPE_CHECKING:
    from collections.abc import Callable

NOW = datetime(2026, 12, 25, 14, 0, tzinfo=UTC)
CLAUDE = "claude-code/claude-opus-5-5"
CODEX = "codex/gpt-5.5"


def ev(kind: str, minutes_ago: int, task: str, source: str, **payload: object) -> dict[str, object]:
    when = (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "event_type": kind,
        "occurred_at": when,
        "task_id": task,
        "attempt_id": "a1",
        "source": source,
        "payload": payload,
    }


def delivery(
    task: str, pr: int, engine_model: str, minutes_ago: int, *, merged: bool = True
) -> list[dict[str, object]]:
    """The records of one delivery: picked, session started with its model, PR opened, maybe merged."""
    source, _, model = engine_model.partition("/")
    rows = [
        ev("loop.picked", minutes_ago + 60, task, source),
        ev("session.started", minutes_ago + 59, task, source, model=model),
        ev("pr.opened", minutes_ago + 30, task, source, pr=pr),
    ]
    return [*rows, ev("pr.merged", minutes_ago, task, source, pr=pr)] if merged else rows


# Claude merges two PRs, Codex merges one and opens one it never merges.
EVENTS = [
    *delivery("a", 1, CLAUDE, 120),
    *delivery("b", 2, CLAUDE, 300),
    *delivery("c", 3, CODEX, 200),
    *delivery("d", 4, CODEX, 90, merged=False),
]


def document(window: str, events: list[dict[str, object]] = EVENTS) -> dict[str, object]:
    """The stats document the command would print for these records."""
    recorded = stats_series.Recorded(events)
    return stats_cmd.stats_document([], [], now=NOW, window=window, recorded=recorded)


class Recorder:
    """Stands in for plotext and keeps each call by name, in order."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def __getattr__(self, name: str) -> Callable[..., None]:
        return lambda *args, **kwargs: self.calls.append((name, args, kwargs))


def _bars_in(window: str) -> tuple[dict[str, Any], set[float], object]:
    """Each bar series' colour by label, the bars' columns and the box the tab's drawing step gives."""
    plot = SimpleNamespace(plt=Recorder())
    tab = SimpleNamespace(chart=stats.CHARTS.index("PRs by model"), curve=False)
    box = stats.StatsTab.draw_chart(cast("Any", tab), cast("Any", plot), document(window))
    pieces = [(args, kwargs) for name, args, kwargs in plot.plt.calls if name == "plot"]
    tints = {kwargs["label"]: kwargs["color"] for _args, kwargs in pieces if kwargs["label"]}
    return tints, {args[0][0] for args, _kwargs in pieces}, box


def test_the_stats_tab_draws_prs_by_model_in_every_window() -> None:
    # The tab's own drawing step, with a stand-in for the plot: a real screen costs seconds.
    drawn = [_bars_in(window) for window in stats.WINDOWS]
    for tints, _xs, box in drawn:
        assert list(tints) == [CLAUDE, CODEX]
        assert isinstance(box, Table)
    assert drawn[0][0] == drawn[1][0] == drawn[2][0]
    # Each bar stands in the middle of its block of one, two or six hours.
    for (_tints, xs, _box), block in zip(drawn, (1, 2, 6), strict=True):
        assert all((x - block / 2) % block == pytest.approx(0) for x in xs)


def test_the_chart_counts_merged_prs_per_model_in_each_window() -> None:
    for window in stats.WINDOWS:
        merged = models.grouped(document(window))
        assert {name: sum(ys) for name, ys in merged.items()} == {CLAUDE: 2, CODEX: 1}
    assert [bars.block_hours(h) for h in (24, 48, 168)] == [1, 2, 6]


def test_a_model_keeps_its_colour_in_every_window() -> None:
    names = [models.ranked(document(window)) for window in stats.WINDOWS]
    tints = [dict(zip(n, models.colours(n), strict=True)) for n in names]
    assert tints[0] == tints[1] == tints[2]
    assert tints[0][CLAUDE] != tints[0][CODEX]
    assert models.colours([CODEX, CLAUDE]) == models.colours([CODEX, CLAUDE])


def test_more_than_six_models_are_drawn_with_the_rest_as_other() -> None:
    many = [row for i in range(8) for row in delivery(f"t{i}", 10 + i, f"engine/model-{i}", 60 + i)]
    merged = models.grouped(document("24h", many))
    assert len(merged) == models.TOP + 1
    assert list(merged)[-1] == models.OTHER
    assert sum(merged[models.OTHER]) == 2
    assert models.colours(list(merged))[-1] == models.GREY


def test_the_table_gives_each_models_four_figures_and_a_dash_when_missing() -> None:
    rows = {row.name: row for row in models.rows(document("24h"))}
    # No CI run was recorded, so first-time passes are missing, never 0 of 0.
    assert rows[CLAUDE] == models.Row(CLAUDE, "2", "2", "-", "1")
    assert rows[CODEX] == models.Row(CODEX, "2", "1", "-", "1")
    nothing = models.rows({"models": {"per_hour": {"x/y": {"opened": [1], "merged": [0]}}}})
    assert nothing == [models.Row("x/y", "1", "0", "-", "-")]


def test_the_table_stands_under_the_prs_by_model_chart_only() -> None:
    chart = stats.CHARTS.index("PRs by model")
    assert stats_charts.DRAWERS[chart] is models.draw_models
    assert {chart: models.table} == stats_charts.NOTES
