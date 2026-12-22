"""The pictures on a pull request also show a project's tabs (issue #2047).

On 19 Dec PR #1908 rebuilt the Quality tab's Summary, and the comment said
no screen of the view changed: the pictures covered only the six sections.
"""

from __future__ import annotations

import functools
import re
from typing import TYPE_CHECKING, Any

from dev_org.tui import shots, shots_tabs
from dev_org.tui.quality import rows as quality_rows
from dev_org.tui.top import DevOrgTop
from dev_org.tui.world import World

if TYPE_CHECKING:
    import pytest


@functools.cache
def _pictures() -> dict[str, str]:
    """The tab pictures, drawn once for both tests: each drawing costs seconds of processor time."""
    return shots.take_tabs()


def test_the_quality_stats_and_upkeep_tabs_are_drawn_at_the_fixed_size_each_time() -> None:
    pictures = _pictures()
    assert tuple(pictures) == tuple(f"tab-{tab}" for tab in shots_tabs.TABS)
    assert shots_tabs.TABS == ("quality", "stats", "upkeep")
    words = {"tab-quality": "whole system", "tab-stats": "Merges", "tab-upkeep": "board-loop"}
    for name, svg in pictures.items():
        rows = {float(y) for y in re.findall(r'<text [^>]*y="([0-9.]+)"', svg)}
        assert len(rows) == shots.SIZE[1] + 1  # the terminal's rows and the window title
        assert words[name] in shots.screen_text(svg)


def test_a_change_to_the_quality_rows_text_changes_the_quality_picture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = _pictures()
    real = quality_rows.bottleneck

    def changed(doc: dict[str, Any]) -> str:
        return real(doc).replace("bottleneck", "weakest part")

    monkeypatch.setattr(quality_rows, "bottleneck", changed)
    after = shots.take_tabs()
    assert before["tab-quality"] != after["tab-quality"]
    assert "weakest part" in shots.screen_text(after["tab-quality"])
    # Drawn a second time, the other tabs come out the same: the pictures repeat.
    assert before["tab-stats"] == after["tab-stats"]
    assert before["tab-upkeep"] == after["tab-upkeep"]


def test_a_slow_start_does_not_move_the_world_the_pictures_show(monkeypatch: pytest.MonkeyPatch) -> None:
    """On a busy machine the clock ticked before the start was over, and the pictures differed."""
    world = World(seed=shots.SEED)
    shown = world.now()
    mounted = DevOrgTop.on_mount
    ticks: list[str] = []

    def slow_start(app: DevOrgTop) -> None:
        mounted(app)
        app.tick()
        ticks.append(world.now())

    monkeypatch.setattr(DevOrgTop, "on_mount", slow_start)
    monkeypatch.setattr(shots, "SCREENS", ())
    monkeypatch.setattr(shots_tabs, "TABS", ())
    shots.take(world)
    assert ticks == [shown, shown]  # the sections and the tabs each start the view once
