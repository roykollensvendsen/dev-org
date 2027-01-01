"""The pictures on a pull request show every Stats chart, not only the first (issue #3395)."""

from __future__ import annotations

import functools
from typing import TYPE_CHECKING, Any

from dev_org.entries.tui import shots, shots_stats, stats, stats_charts

if TYPE_CHECKING:
    import pytest

_DRAW = shots_stats.take


@functools.cache
def _charts() -> dict[str, str]:
    """The charts drawn once for the tests: each drawing costs seconds."""
    return _DRAW()


def test_every_stats_chart_and_the_curve_is_pictured_at_the_pr_size() -> None:
    names = set(_charts())
    wanted = {shots_stats.picture(chart) for chart in stats.CHARTS[1:]}
    assert names == {*wanted, "stats-merges-curve"}
    assert shots_stats.SIZE == shots.SIZE
    assert len(set(_charts().values())) == len(names)


def test_a_change_to_one_charts_code_changes_its_picture_only(monkeypatch: pytest.MonkeyPatch) -> None:
    before = _charts()
    original = stats_charts.DRAWERS[1]

    def changed(plot: Any, doc: dict[str, object], *, curve: bool) -> Any:
        drawn = original(plot, doc, curve=curve)
        plot.plt.title("changed by the pull request")
        return drawn

    monkeypatch.setitem(stats_charts.DRAWERS, 1, changed)
    after = shots_stats.take()
    differ = [name for name in after if before[name] != after[name]]
    assert differ == [shots_stats.picture(stats.CHARTS[1])]
